#!/usr/bin/env python3
# Atualizador das rigs a partir do GitHub (repo publico so de distribuicao, sem segredos).
# Seguranca: o manifesto precisa ter assinatura ed25519 valida (chave publica fixada na rig); caminhos e servicos
# so os da lista PERMITIDO; versao (seq) nunca anda para tras. Baixa manifest.json, confere SHA-256 de cada arquivo, compila, troca com backup, reinicia SO o servico
# do vigia (nunca o minerador), confere que subiu e volta ao arquivo anterior se falhar. Avisa no Telegram.
#   rigs_update.py            aplica o que mudou      rigs_update.py --teste   so mostra
#   rigs_update.py --versao   mostra a versao aplicada
# v53: exaustor.py permitido (controle dos exaustores da sala da casa)
# v52: pedido assinado de teste de moeda (xmr/xtm/xel) para rigs de CPU.
# v50: canal de PATCHES assinados (so trocas de texto exato em arquivos da lista PATCH_ALVOS; nunca codigo novo executavel nem comandos).
import glob, hashlib, json, os, re, shutil, subprocess, sys, time, urllib.request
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
             "/home/user/vigia_versoes.py": None, "/home/user/feed_gate.py": None, "/home/user/hive_mirror.py": None, "/home/user/prl_registro.py": None, "/home/user/exaustor.py": None}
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

# ---------- v50: patches assinados (dados, nao codigo) ----------
# Um patch e um JSON com trocas de TEXTO EXATO num arquivo da lista abaixo. Ele so vale se: (1) esta no manifesto assinado,
# (2) o SHA-256 do JSON confere, (3) o nome desta rig esta na lista do patch, (4) nao expirou, (5) o texto antigo aparece
# exatamente 1 vez, (6) o texto novo nao usa nada da lista proibida, (7) o arquivo novo compila. Depois reinicia so o servico
# do alvo, confere que subiu e, se falhar, volta ao arquivo anterior. Nunca aplica com minerador carregando (<10 min).
# Para parar tudo na hora: criar o arquivo /home/user/patch_off na rig.
PATCH_ALVOS = {"/home/user/switcher_krx_prl.py": "switcher-krx-prl", "/home/user/central_bot.py": "central-bot",
               "/home/user/pool_krx.py": None, "/home/user/publica_rig.py": "publica-rig"}   # v114 (31/12): so para publicar a moeda da CPU no feed
PATCH_OFF = "/home/user/patch_off"
PROIBIDO = ("eval(", "exec(", "__import__", "os.system", "os.popen", "import socket", "urllib", "requests", "http.client", "curl ",
            "wget", "base64", "pickle", "marshal", "ctypes", "authorized_keys", "chmod", "rm -rf", "/dev/tcp", "ssh-", "api.telegram",
            "rig.conf", "/etc/", "crontab", "pip install", "apt ", "paramiko")
MAX_TROCAS, MAX_TEXTO = 12, 9000
MINERADORES = ("fl4shminer", "fckhash", "keryx-miner-su", "xmrig", "SRBMiner-MULTI", "wildrig-ng", "srbminer-multi", "lolMiner")

def miner_carregando(limite=600):
    """True se algum minerador conhecido subiu ha menos de `limite` s (nao mexer durante o carregamento)."""
    try:
        out = subprocess.run(["ps", "-eo", "etimes=,comm="], capture_output=True, text=True, timeout=20).stdout
        for ln in out.splitlines():
            t = ln.split(None, 1)
            if len(t) == 2 and t[1].strip() in MINERADORES and t[0].isdigit() and int(t[0]) < limite:
                return True
    except Exception:
        return True   # na duvida, adia
    return False

def valida_spec(spec, entrada):
    """Devolve texto do erro ou None. A lista de alvos e as regras ficam AQUI (na rig), nao no repositorio."""
    if spec.get("id") != entrada.get("id"):
        return "id diferente"
    alvo = spec.get("alvo")
    if alvo not in PATCH_ALVOS:
        return "alvo fora da lista"
    ops = spec.get("ops")
    if not isinstance(ops, list) or not 1 <= len(ops) <= MAX_TROCAS:
        return "ops invalidas"
    for o in ops:
        if o.get("tipo") == "trocar":
            chaves = ("antigo", "novo")
        elif o.get("tipo") == "bloco":
            chaves = ("inicio", "fim", "novo")
        else:
            return "tipo de op desconhecido"
        for c in chaves:
            if not isinstance(o.get(c), str) or len(o[c]) > MAX_TEXTO or (c != "novo" and not o[c]):
                return "op com campo invalido"
        baixo = o["novo"].lower()
        for x in PROIBIDO:
            if x in baixo:
                return "texto novo usa algo proibido (%s)" % x.strip()
    return None

def aplica_ops(txt, ops):
    """Devolve (novo_texto, ja_aplicado). Levanta ValueError se o texto antigo nao confere exatamente."""
    if all(o["novo"] and o["novo"] in txt and (o.get("antigo") is None or o["antigo"] not in txt) for o in ops):
        return txt, True
    for o in ops:
        if o["tipo"] == "trocar":
            if txt.count(o["antigo"]) != 1:
                raise ValueError("texto antigo nao confere (%d ocorrencias)" % txt.count(o["antigo"]))
            txt = txt.replace(o["antigo"], o["novo"], 1)
        else:
            if txt.count(o["inicio"]) != 1 or txt.count(o["fim"]) != 1:
                raise ValueError("marcadores nao conferem")
            i, f = txt.index(o["inicio"]), txt.index(o["fim"])
            if f <= i or f - i > 12000:
                raise ValueError("bloco invalido")
            txt = txt[:i] + o["novo"] + txt[f:]
    return txt, False

def aplicar_patches(man, est, teste):
    lista = man.get("patches") or []
    if not lista:
        return
    if os.path.exists(PATCH_OFF):
        log("patches desligados (patch_off)"); return
    import socket
    nome = socket.gethostname()
    tag = hashlib.sha256(("rigs-v50:" + nome).encode()).hexdigest()[:16]   # o repositorio publico nao leva o nome das rigs
    reg = est.setdefault("patches", {})
    for ent in lista:
        pid = str(ent.get("id", ""))
        r = reg.get(pid, {})
        if r.get("ok") or (r.get("ruim") and time.time() - r["ruim"] < 21600):
            continue
        if tag not in (ent.get("rigs") or []) or not pid or len(str(ent.get("sha256", ""))) != 64 \
                or not str(ent.get("src", "")).startswith("rigs/") or ".." in ent["src"]:
            continue
        if time.time() > float(ent.get("expira", 0)):
            continue
        def falhou(msg, avisar=True):
            reg[pid] = {"ruim": time.time(), "msg": msg}; salvar(est)
            log("patch %s: %s" % (pid, msg))
            if avisar and not r.get("avisado"):
                reg[pid]["avisado"] = True; salvar(est)
                aviso("⚠️ Ajuste %s NÃO aplicado em %s: %s. Nada foi alterado." % (pid, nome, msg))
        try:
            d = baixar(ent["src"])
            if sha(d) != ent["sha256"]:
                falhou("arquivo do ajuste com hash errado"); continue
            spec = json.loads(d.decode("utf-8"))
            erro = valida_spec(spec, ent)
            if erro:
                falhou(erro); continue
            alvo = spec["alvo"]
            if not os.path.exists(alvo):
                continue   # esta rig nao tem esse arquivo
            antes = open(alvo, encoding="utf-8").read()
            novo, ja = aplica_ops(antes, spec["ops"])
            if ja:
                reg[pid] = {"ok": time.time(), "sha": sha_arq(alvo), "nota": "ja estava aplicado"}
                est.setdefault("integ", {})[alvo] = sha_arq(alvo); salvar(est)
                log("patch %s: ja estava aplicado" % pid); continue
            compile(novo, alvo, "exec")
            if teste:
                log("patch %s: aplicaria em %s" % (pid, os.path.basename(alvo))); continue
            if miner_carregando():
                log("patch %s: minerador carregando; adio" % pid); continue
            pasta = os.path.join(BAK, "patch_" + pid + "_" + time.strftime("%Y%m%d_%H%M%S")); os.makedirs(pasta, exist_ok=True)
            bak = os.path.join(pasta, os.path.basename(alvo)); shutil.copy2(alvo, bak)
            tmp = alvo + ".patch_novo"
            open(tmp, "w", encoding="utf-8").write(novo)
            os.chmod(tmp, 0o644); os.replace(tmp, alvo)
            svc = PATCH_ALVOS[alvo]
            if svc and not reiniciar(svc):
                shutil.copy2(bak, alvo)
                try: subprocess.run(["systemctl", "restart", svc], timeout=int(os.environ.get("RU_TIMEOUT", "180")))
                except Exception: pass
                falhou("servico %s nao subiu; voltei ao arquivo anterior" % svc); continue
            reg[pid] = {"ok": time.time(), "sha": sha_arq(alvo)}
            est.setdefault("integ", {})[alvo] = sha_arq(alvo); salvar(est)
            aviso("🔧 Ajuste %s aplicado em %s (%s). Minerador não foi tocado. Backup guardado na rig." % (pid, nome, ent.get("descricao", "")[:90]))
        except Exception as e:
            falhou("%s: %s" % (type(e).__name__, str(e)[:80]))

def confere_integridade(est):
    """Alerta (1x/dia) se um arquivo da lista PATCH_ALVOS mudou fora do atualizador (ex.: edicao manual ou invasao). So avisa o NOME."""
    integ = est.setdefault("integ", {})
    mudou = []
    for p in PATCH_ALVOS:
        h = sha_arq(p)
        if h is None:
            continue
        if p not in integ:
            integ[p] = h
        elif integ[p] != h:
            mudou.append(os.path.basename(p)); integ[p] = h
    salvar(est)
    if mudou and time.time() - est.get("av_integ", 0) > 86400:
        est["av_integ"] = time.time(); salvar(est)
        aviso("🔎 Arquivo mudou fora do atualizador nesta rig: %s. Se foi edição sua ou minha, ignore; se não foi, me avise." % ", ".join(mudou))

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
    try:   # v102: APROVAR pools pendentes da guarda, assinado, 1 vez por numero. So se TODOS os pendentes forem pools *.kryptex.network (nenhuma carteira nova).
        ga = man.get("guarda_aprovar") or {}
        import socket as _s4
        _tag4 = hashlib.sha256(("rigs-v50:" + _s4.gethostname()).encode()).hexdigest()[:16]
        if ga and int(ga.get("seq", 0)) > int(est.get("ga_feito", 0)) and _tag4 in (ga.get("rigs") or []) and not teste \
                and not os.path.exists(PATCH_OFF):
            est["ga_feito"] = int(ga["seq"]); salvar(est)
            try:
                pend = json.load(open("/home/user/guarda_pend.json"))
            except Exception:
                pend = {}
            hosts = [k[1:] for k in pend if k.startswith("p")]
            outros = [k for k in pend if not k.startswith("p")]
            if pend and hosts and not outros and all(re.fullmatch(r"[a-z0-9-]+\.kryptex\.network", h) for h in hosts):
                open("/home/user/guarda_resposta", "w").write("aprovar")
                aviso("\U0001f6e1 Aprovacao assinada enviada a guarda: so pools do Kryptex (%s). Nenhuma carteira nova." % ", ".join(sorted(hosts)))
            else:
                aviso("\U0001f6e1 Aprovacao assinada NAO enviada: ha pendencia que nao e so pool do Kryptex (ou nao ha pendencia). Fale com o Claude.")
    except Exception as e:
        log("guarda_aprovar falhou: %s" % type(e).__name__)
    try:   # v98: pedido (assinado, 1 vez por numero) para REINICIAR o servico da guarda de carteiras, so para ela reler os perfis. Nao muda lista nem config.
        gr = man.get("guarda_reload") or {}
        import socket as _s3
        _tag3 = hashlib.sha256(("rigs-v50:" + _s3.gethostname()).encode()).hexdigest()[:16]
        if gr and int(gr.get("seq", 0)) > int(est.get("gr_feito", 0)) and _tag3 in (gr.get("rigs") or []) and not teste \
                and not os.path.exists(PATCH_OFF):
            est["gr_feito"] = int(gr["seq"]); salvar(est)
            r = subprocess.run("timeout 60 systemctl restart guarda-carteiras.service", shell=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=70)
            aviso("\U0001f6e1 Guarda de carteiras reiniciada por pedido assinado (rc=%d), para reler os perfis de moeda. Nenhuma lista foi alterada." % r.returncode)
    except Exception as e:
        log("guarda_reload falhou: %s" % type(e).__name__)
    try:   # v97: pedido de ajuste de OC (assinado, 1 vez por numero, so a rig da tag)
        oc = man.get("oc_set") or {}
        import socket as _s2
        _tag2 = hashlib.sha256(("rigs-v50:" + _s2.gethostname()).encode()).hexdigest()[:16]
        if oc and int(oc.get("seq", 0)) > int(est.get("oc_feito", 0)) and _tag2 in (oc.get("rigs") or []) and not teste \
                and not os.path.exists(PATCH_OFF) and os.path.exists("/hive-config/nvidia-oc.conf"):
            est["oc_feito"] = int(oc["seq"]); salvar(est)
            aplica_oc(oc, _tag2)
    except Exception as e:
        log("oc_set falhou: %s" % type(e).__name__)
    try:   # v52: pedido de TESTE de moeda (so xmr/xtm/xel, so rigs de CPU/bancada), no manifesto ASSINADO, 1 vez por numero. O trocador faz rollback sozinho.
        tm = man.get("teste_moeda") or {}
        import socket as _s
        _tag = hashlib.sha256(("rigs-v50:" + _s.gethostname()).encode()).hexdigest()[:16]
        if tm and int(tm.get("seq", 0)) > int(est.get("tm_feito", 0)) and _tag in (tm.get("rigs") or []) \
                and tm.get("moeda") in ("xmr", "xtm", "xel") and role in ("cpu", "bancada", "main") and not teste \
                and os.path.exists("/home/user/cpu_switcher.py") and not os.path.exists(PATCH_OFF):
            if miner_carregando():
                log("teste de moeda: minerador carregando; adio")
            else:
                est["tm_feito"] = int(tm["seq"]); salvar(est); globals()["TM_LANCADO"] = True
                subprocess.Popen([sys.executable, "/home/user/cpu_switcher.py", "--forcar", tm["moeda"]], cwd="/home/user", stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                aviso("🧪 Teste de moeda (%s) iniciado nesta rig por pedido assinado. Volta sozinha se falhar." % tm["moeda"].upper())
    except Exception as e:
        log("teste de moeda falhou: %s" % type(e).__name__)
    arqs = man.get("roles", {}).get(role)
    if arqs is None:
        log("papel %s nao existe no manifesto" % role); return 1
    for a in arqs:   # so caminhos/servicos da lista fixa; src sem ".." nem caminho absoluto
        if a.get("dst") not in PERMITIDO or (a.get("restart") or None) != PERMITIDO[a["dst"]] \
                or not str(a.get("src", "")).startswith("files/") or ".." in a["src"] or len(str(a.get("sha256", ""))) != 64:
            aviso("🚨 Pacote assinado pede algo fora da lista permitida (%s). Recusei." % os.path.basename(str(a.get("dst"))))
            return 1
    try:
        aplicar_patches(man, est, teste)
        confere_integridade(est)
    except Exception as e:   # nada do canal de patches pode derrubar a atualizacao normal
        log("patches: erro %s" % type(e).__name__)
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
        if isinstance(e, ValueError) and str(e).startswith("hash nao confere") and est.get("lag_n", 0) < 6:
            # o GitHub ainda serve o arquivo antigo (atraso de alguns minutos): tenta de novo na proxima rodada, sem marcar a versao como ruim
            est["lag_n"] = est.get("lag_n", 0) + 1; salvar(est)
            log("arquivo ainda nao chegou ao GitHub (%d); tento de novo" % est["lag_n"]); return 0
        est["lag_n"] = 0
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
    est["versao"] = man.get("versao"); est["seq"] = seq; est["quando"] = time.strftime("%d/%m %H:%M"); est.pop("ruim", None); est["lag_n"] = 0; salvar(est)
    aviso("🔄 Vigia atualizado (%s): %s. Minerador não foi tocado." % (man.get("versao"), ", ".join(os.path.basename(a["dst"]) for a, _ in novos)))
    return 0

TM_LANCADO = False

def aplica_oc(oc, tag):
    """v97: ajuste de overclock NVIDIA pedido no manifesto ASSINADO (so CLOCK e LCLOCK, com limites fixos). Guarda copia, aplica com o proprio nvidia-oc do Hive e avisa o que leu."""
    conf = "/hive-config/nvidia-oc.conf"
    bakd = "/home/user/oc_bak"
    try:
        if oc.get("restaurar"):
            alvo = sorted(glob.glob(bakd + "/nvidia-oc.conf.*"))
            if not alvo:
                aviso("OC: nao ha copia para restaurar."); return
            shutil.copyfile(alvo[0], conf)   # a copia mais antiga = o original
            texto = "OC restaurado ao original (copia de antes do teste)."
        else:
            lc, cl = int(oc.get("lclock")), int(oc.get("clock"))
            me = int(oc["mem"]) if oc.get("mem") is not None else None      # offset de memoria (MEM)
            lm = int(oc["lmem"]) if oc.get("lmem") is not None else None    # trava de memoria (LMEM); 0 = sem trava
            if not (lc == 0 or 600 <= lc <= 1700) or not (-200 <= cl <= 300) \
                    or (me is not None and not (-400 <= me <= 400)) or (lm is not None and not (lm == 0 or 405 <= lm <= 1000)):
                aviso("OC: valores fora do limite permitido; nada foi mudado."); return
            os.makedirs(bakd, exist_ok=True)
            if not glob.glob(bakd + "/nvidia-oc.conf.*"):
                shutil.copyfile(conf, bakd + "/nvidia-oc.conf.original")
            novo = {"CLOCK": cl, "LCLOCK": lc}
            if me is not None: novo["MEM"] = me
            if lm is not None: novo["LMEM"] = lm
            linhas, vistos = [], set()
            for l in open(conf).read().splitlines():
                m = re.match(r'^(CLOCK|LCLOCK|MEM|LMEM)="?([^"]*)"?\s*$', l.strip())
                if m and m.group(1) in novo:
                    n = max(1, len(m.group(2).split()))
                    v = novo[m.group(1)]
                    l = '%s="%s"' % (m.group(1), "" if (m.group(1) in ("LMEM", "LCLOCK") and v == 0) else " ".join([str(v)] * n)); vistos.add(m.group(1))
                linhas.append(l)
            for k, v in novo.items():
                if k not in vistos:
                    linhas.append('%s="%s"' % (k, "" if (k in ("LMEM", "LCLOCK") and v == 0) else v))
            for k, cmd in (("LMEM", "nvidia-smi -rmc"), ("LCLOCK", "nvidia-smi -rgc")):
                if novo.get(k) == 0:   # tirar a trava que ja esta ativa (o nvidia-oc sozinho nao solta)
                    subprocess.run("timeout 30 " + cmd, shell=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=40)
            open(conf, "w").write("\n".join(linhas) + "\n")
            texto = "OC aplicado: nucleo offset (CLOCK)=%d, trava do nucleo (LCLOCK)=%d MHz; memoria: offset %s, trava %s." % (cl, lc, ("nao mexi" if me is None else me), ("nao mexi" if lm is None else (lm or "sem trava")))
        r = subprocess.run("nvidia-oc", shell=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
        aviso("\u2699\ufe0f %s (nvidia-oc rc=%d). Confira com /oc." % (texto, r.returncode))
    except Exception as e:
        log("oc falhou: %s" % type(e).__name__)
        aviso("OC: nao consegui aplicar (%s). A copia do original esta guardada." % type(e).__name__)

def lanca_trocador():
    """rigs de CPU: dispara o trocador de moeda (separado, com trava propria). Nunca derruba o atualizador."""
    if TM_LANCADO:
        return   # um teste de moeda acabou de ser iniciado (ele segura a trava); o trocador normal volta na proxima rodada
    try:
        if open(ROLE_F).read().strip() not in ("cpu", "bancada", "main"):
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
