#!/usr/bin/env python3
# Atualizador das rigs a partir do GitHub (repo publico so de distribuicao, sem segredos).
# Seguranca: o manifesto precisa ter assinatura ed25519 valida (chave publica fixada na rig); caminhos e servicos
# so os da lista PERMITIDO; versao (seq) nunca anda para tras. Baixa manifest.json, confere SHA-256 de cada arquivo, compila, troca com backup, reinicia SO o servico
# do vigia (nunca o minerador), confere que subiu e volta ao arquivo anterior se falhar. Avisa no Telegram.
#   rigs_update.py            aplica o que mudou      rigs_update.py --teste   so mostra
#   rigs_update.py --versao   mostra a versao aplicada
import hashlib, json, os, shutil, subprocess, sys, time, urllib.request
sys.path.insert(0, "/home/user")
BASE = os.environ.get("RU_BASE", "https://raw.githubusercontent.com/jonathans1994-creator/rigs-vigia-dist/main")
ROLE_F = "/home/user/rig_role"
EST = "/home/user/upd_estado.json"
BAK = "/home/user/upd_bak"
MAX_BYTES = 400000
PUB = "/home/user/rigs_pub.pem"      # chave publica fixada na rig (NAO vem do GitHub, nao e atualizada por ele)
# Lista fixa do que um pacote pode mexer: mesmo que o manifesto (assinado) peca outra coisa, a rig recusa.
PERMITIDO = {"/home/user/vigia_cpu.py": "vigia-cpu", "/home/user/vigia_extra.py": "vigia-extra",
             "/home/user/rigs_update.py": None, "/home/user/backup_config.py": None,
             "/home/user/cpu_switcher.py": None, "/home/user/rig_diag.py": None,
             "/home/user/vigia_versoes.py": None, "/home/user/feed_gate.py": None, "/home/user/hive_mirror.py": None, "/home/user/prl_registro.py": None}
SERVICOS = {"vigia-cpu", "vigia-extra"}

def log(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)

def aviso(msg):
    try:
        import notifica
        notifica.enviar(msg)
    except Exception as e:
        log("sem aviso: %s" % type(e).__name__)

def verificar(man_b, sig_b):
    """True so se a assinatura ed25519 do manifesto confere com a chave publica da rig."""
    if not os.path.exists(PUB):
        return False
    d = "/tmp/ru_%d" % os.getpid(); os.makedirs(d, mode=0o700, exist_ok=True)
    try:
        open(d + "/m", "wb").write(man_b); open(d + "/s", "wb").write(sig_b)
        r = subprocess.run(["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", PUB, "-in", d + "/m",
                            "-sigfile", d + "/s"], capture_output=True, timeout=20)
        return r.returncode == 0
    except Exception:
        return False
    finally:
        shutil.rmtree(d, ignore_errors=True)

def baixar(path):
    rq = urllib.request.Request("%s/%s?t=%d" % (BASE, path, int(time.time())), headers={"User-Agent": "rigs-update"})
    with urllib.request.urlopen(rq, timeout=30) as r:
        d = r.read(MAX_BYTES + 1)
    if len(d) > MAX_BYTES:
        raise ValueError("arquivo grande demais: " + path)
    return d

def sha(b):
    return hashlib.sha256(b).hexdigest()

def sha_arq(p):
    try:
        return sha(open(p, "rb").read())
    except Exception:
        return None

def estado():
    try:
        return json.load(open(EST))
    except Exception:
        return {}

def salvar(e):
    json.dump(e, open(EST + ".tmp", "w")); os.replace(EST + ".tmp", EST)

def ativo(svc):
    return subprocess.run(["systemctl", "is-active", svc], capture_output=True, text=True).stdout.strip() == "active"

def reiniciar(svc):
    try: subprocess.run(["systemctl", "restart", svc], timeout=int(os.environ.get("RU_TIMEOUT", "180")))   # pendrive lento demora
    except subprocess.TimeoutExpired: pass   # confere pelo estado do servico logo abaixo
    time.sleep(int(os.environ.get("RU_ESPERA", "20")))   # espera o servico firmar antes de conferir
    return ativo(svc)

def main(argv):
    teste = "--teste" in argv
    try:
        role = open(ROLE_F).read().strip()
    except Exception:
        log("sem /home/user/rig_role"); return 1
    est = estado()
    if "--versao" in argv:
        print(role, est.get("versao", "-"), est.get("quando", "-")); return 0
    try:
        man_b = baixar("manifest.json"); sig_b = baixar("manifest.sig")
    except Exception as e:
        log("manifesto indisponivel: %s" % type(e).__name__); return 0
    if not verificar(man_b, sig_b):
        # o cache do GitHub pode entregar manifesto e assinatura de momentos diferentes (logo apos um push): espera e tenta 1 vez
        try:
            time.sleep(int(os.environ.get("RU_RETRY", "45")))
            man_b = baixar("manifest.json"); sig_b = baixar("manifest.sig")
        except Exception as e:
            log("manifesto indisponivel na segunda tentativa: %s" % type(e).__name__); return 0
    if verificar(man_b, sig_b):
        if est.get("assin_falhas"): est["assin_falhas"] = 0; salvar(est)
    else:
        log("ASSINATURA INVALIDA")
        est["assin_falhas"] = int(est.get("assin_falhas", 0)) + 1; salvar(est)
        if est["assin_falhas"] < 2:   # v49: 1a recusa e quase sempre o GitHub entregando manifesto e assinatura de momentos diferentes; so alerta se repetir na rodada seguinte
            log("1a recusa seguida; nao aviso ainda, tento de novo na proxima rodada"); return 0
        if time.time() - est.get("av_assin", 0) > 86400:
            est["av_assin"] = time.time(); salvar(est)
            aviso("🚨 O pacote de atualização do GitHub veio com assinatura inválida. Ignorei e não apliquei nada. "
                  "Se você não mexeu no repositório, alguém pode ter tentado alterá-lo.")
        return 1
    try:
        man = json.loads(man_b.decode("utf-8"))
        seq = int(man["seq"])
    except Exception:
        log("manifesto malformado"); return 1
    if seq < int(est.get("seq", 0)):
        log("pacote mais antigo (seq %d < %d); recusado" % (seq, est.get("seq", 0))); return 1
    try:   # pedido de diagnostico (somente leitura): vem no manifesto ASSINADO; so roda uma vez por numero
        ped = int(man.get("diag_seq", 0))
        if ped > int(est.get("diag_feito", 0)) and not teste and os.path.exists("/home/user/rig_diag.py"):
            est["diag_feito"] = ped; salvar(est)
            subprocess.Popen([sys.executable, "/home/user/rig_diag.py"] + (["--completo"] if man.get("diag_modo") == "completo" else []), cwd="/home/user", stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            log("diagnostico %d disparado" % ped)
    except Exception as e:
        log("diagnostico falhou: %s" % type(e).__name__)
    arqs = man.get("roles", {}).get(role)
    if arqs is None:
        log("papel %s nao existe no manifesto" % role); return 1
    for a in arqs:   # so caminhos/servicos da lista fixa; src sem ".." nem caminho absoluto
        if a.get("dst") not in PERMITIDO or (a.get("restart") or None) != PERMITIDO[a["dst"]] \
                or not str(a.get("src", "")).startswith("files/") or ".." in a["src"] or len(str(a.get("sha256", ""))) != 64:
            aviso("🚨 Pacote assinado pede algo fora da lista permitida (%s). Recusei." % os.path.basename(str(a.get("dst"))))
            return 1
    pend = [a for a in arqs if sha_arq(a["dst"]) != a["sha256"]]
    if not pend:
        if est.get("versao") != man.get("versao"):
            est["versao"] = man.get("versao"); est["seq"] = seq; est["quando"] = time.strftime("%d/%m %H:%M"); salvar(est)
        log("tudo em dia (%s)" % man.get("versao")); return 0
    ruim = est.get("ruim", {})
    if ruim.get("versao") == man.get("versao") and time.time() - ruim.get("ts", 0) < 86400:
        log("versao %s falhou ha menos de 24 h; nao tento de novo" % man.get("versao")); return 0
    log("a atualizar: %s" % ", ".join(os.path.basename(a["dst"]) for a in pend))
    if teste:
        return 0
    pasta = os.path.join(BAK, time.strftime("%Y%m%d_%H%M%S")); os.makedirs(pasta, exist_ok=True)
    novos = []
    try:
        for a in pend:   # 1) baixa e confere tudo antes de mexer em qualquer coisa
            d = baixar(a["src"])
            if sha(d) != a["sha256"]:
                raise ValueError("hash nao confere: " + a["src"])
            tmp = a["dst"] + ".novo"
            open(tmp, "wb").write(d)
            if a["dst"].endswith(".py"):
                compile(d, a["dst"], "exec")   # so checa a sintaxe, nao grava nada
            novos.append((a, tmp))
    except Exception as e:
        for a, tmp in novos:
            try: os.remove(tmp)
            except Exception: pass
        est["ruim"] = {"versao": man.get("versao"), "ts": time.time()}; salvar(est)
        aviso("⚠️ Atualização do vigia NÃO aplicada (%s): %s. Nada foi alterado." % (man.get("versao"), type(e).__name__))
        return 1
    feitos = []
    try:
        for a, tmp in novos:   # 2) troca com backup
            if os.path.exists(a["dst"]):
                shutil.copy2(a["dst"], os.path.join(pasta, os.path.basename(a["dst"])))
            os.chmod(tmp, 0o644); os.replace(tmp, a["dst"]); feitos.append(a)
        for svc in sorted({a["restart"] for a, _ in novos if a.get("restart")}):   # 3) reinicia so o vigia
            if not reiniciar(svc):
                raise RuntimeError("servico %s nao subiu" % svc)
    except Exception as e:
        for a in feitos:   # volta tudo
            b = os.path.join(pasta, os.path.basename(a["dst"]))
            if os.path.exists(b):
                shutil.copy2(b, a["dst"])
        for svc in sorted({a["restart"] for a in feitos if a.get("restart")}):
            try: subprocess.run(["systemctl", "restart", svc], timeout=int(os.environ.get("RU_TIMEOUT", "180")))
            except Exception: pass   # rollback nunca derruba o atualizador
        est["ruim"] = {"versao": man.get("versao"), "ts": time.time()}; salvar(est)
        aviso("⚠️ Atualização do vigia (%s) falhou e voltei ao anterior: %s." % (man.get("versao"), e))
        return 1
    est["versao"] = man.get("versao"); est["seq"] = seq; est["quando"] = time.strftime("%d/%m %H:%M"); est.pop("ruim", None); salvar(est)
    aviso("🔄 Vigia atualizado (%s): %s. Minerador não foi tocado." % (man.get("versao"), ", ".join(os.path.basename(a["dst"]) for a, _ in novos)))
    return 0

def lanca_trocador():
    """rigs de CPU: dispara o trocador de moeda (separado, com trava propria). Nunca derruba o atualizador."""
    try:
        if open(ROLE_F).read().strip() not in ("cpu", "bancada"):
            return
        p = "/home/user/cpu_switcher.py"
        if os.path.exists(p):
            subprocess.Popen([sys.executable, p], cwd="/home/user", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception as e:
        log("trocador nao iniciou: %s" % type(e).__name__)

if __name__ == "__main__":
    rc = main(sys.argv[1:])
    if len(sys.argv) == 1:
        lanca_trocador()
    sys.exit(rc)
