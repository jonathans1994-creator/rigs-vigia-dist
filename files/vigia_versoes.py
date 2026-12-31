#!/usr/bin/env python3
"""Vigia + atualizador dos mineradores (v3, unificado para todas as rigs).
Roda por timer do systemd. Para cada minerador da rig:
  - todos os mineradores da lista da rig (supr, fl4shminer, fckhash, wildrig, srbminer,
    srbminer_custom, xmrig) sao ATUALIZADOS sozinhos: mede hashrate e consumo antes,
    instala a versao nova (inclusive beta), mede depois e VOLTA A VERSAO se piorar.
  - nao mexe em nada durante teste de mineradores ou manutencao (arquivos de trava).
Uso:
  vigia_versoes.py --perfil rig1|rig2          roda tudo (atualiza + avisa)
  vigia_versoes.py --perfil rig1 --teste       so mostra o que faria (nao instala, nao manda Telegram)
  vigia_versoes.py --perfil rig1 --forcar supr reinstala a versao atual e mede (teste do fluxo)
  vigia_versoes.py --marcar NOME VERSAO        diz qual versao esta instalada (xmrig, srbminer...)
  vigia_versoes.py --auto NOME on|off          liga/desliga a atualizacao automatica de um minerador
"""
import os, re, sys, json, time, shutil, socket, subprocess, fcntl, urllib.request, urllib.parse

PASTA = os.environ.get("VIGIA_DIR", "/home/user")
ESTADO = os.path.join(PASTA, "vigia_estado.json")
PERFIS = os.path.join(PASTA, "perfis")
BAK = os.path.join(PASTA, "vigia_bak")
BOT_ESTADO = os.path.join(PASTA, "switcher_estado.json")
HIVE_CFG = os.environ.get("HIVE_CONFIG", "/hive-config")
CUSTOM_DIR = "/hive/miners/custom"
RUN = "/run/hive"
LIM_HASH = 0.92   # volta a versao se o hashrate cair mais de ~8%
LIM_POT = 1.06    # ... ou se o consumo subir mais de ~6% sem o hashrate subir junto
POS_ESTAB = 300   # segundos de espera depois que o minerador volta, antes de medir
SEM_TROCA = 1500  # nao atualiza se o bot trocou de moeda ha menos de 25 min
TRAVAS = [os.path.join(PASTA, "manutencao"), os.path.join(PASTA, "teste_ativo.json")]  # existindo, nao atualiza
REJ_MAX = 15.0    # volta a versao se mais de 15% dos shares forem rejeitados (normal: menos de 1%)
RIG_CONF = os.environ.get("HIVE_RIG_CONF", "/hive-config/rig.conf")
INCLUIR_PRE = True  # versoes beta tambem entram: o teste de hash/consumo decide e volta a antiga se piorar

# nome: repo, padrao do arquivo do pacote, pasta em /hive/miners/custom, perfil, espera maxima p/ voltar a minerar (s)
AUTO = {
    "supr":       dict(repo="ocminer/keryx-miner-supr", asset=r"^keryx-miner-supr-modern-\d[\d.]*\.tar\.gz$",
                       dir="keryx-miner-supr-modern", perfil="KRX", espera=1800),
    "fl4shminer": dict(repo="Fl4sh9174/Fl4shMiner", asset=r"^fl4shminer-v\d[\d.]*\.tar\.gz$",
                       dir="fl4shminer", perfil="PRL", espera=900),
    "fckhash":    dict(repo="fearke85/fckhash-miner", asset=r"^fckhash-\d[\d.]*\.tar\.gz$",
                       dir="fckhash", perfil=None, espera=900),
    "wildrig":    dict(repo="andru-kun/wildrig-ng", asset=r"^wildrig-ng-custom-\d[\d.]*\.tar\.gz$",
                       dir="wildrig-ng-custom", perfil=None, espera=900),
    # mesmo release do SRBMiner, mas o pacote "custom" (link proprio) para usar 2 SRBMiner no Hive
    "srbminer_custom": dict(repo="doktor83/SRBMiner-Multi", asset=r"^srbminer_custom-\d[\d.]*\.tar\.gz$",
                       dir="srbminer_custom", perfil=None, espera=900),
}
SO_AVISO = {  # versao instalada guardada em vigia_estado.json (use --marcar)
    "xmrig":        "xmrig/xmrig",
    "srbminer":     "doktor83/SRBMiner-Multi",
}
POR_RIG = {
    "rig1": ["supr", "fl4shminer", "fckhash", "xmrig", "srbminer"],
    "rig2": ["supr", "fl4shminer", "fckhash", "xmrig", "srbminer"],
    "rig3": ["wildrig", "xmrig", "srbminer"],
    "bancada": ["srbminer", "srbminer_custom", "xmrig"],
    "cpu": ["xmrig"],
}
XMRIG_DIR = "/hive/miners/xmrig-new/xmrig"
XMRIG_API = "http://127.0.0.1:60070/2/summary"
XMRIG_ASSET = r"^xmrig-\d[\d.]*-linux-static-x64\.tar\.gz$"
SRB_DIR = "/hive/miners/srbminer"
SRB_API = "http://127.0.0.1:21550"
SRB_ASSET = r"^SRBMiner-Multi-\d+-\d+-\d+-Linux\.tar\.gz$"
SRB_BIN = "SRBMiner-MULTI"
VER = re.compile(r"(\d+(?:\.\d+){1,3})")
NOME_RIG = socket.gethostname()


# ---------- utilitarios (os testes trocam estes) ----------
def agora():
    return time.time()


def dormir(s):
    time.sleep(s)


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "vigia-versoes/2.0",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def ambiente_hive():
    """Ambiente que o terminal do Hive tem e o systemd nao tem: le /etc/environment (RIG_CONF, WALLET_CONF...)."""
    amb = dict(os.environ)
    try:
        with open("/etc/environment") as f:
            for lin in f:
                lin = lin.strip()
                if not lin or lin.startswith("#") or "=" not in lin:
                    continue
                k, v = lin.split("=", 1)
                k = k.strip()
                if k.startswith("export "):
                    k = k[7:].strip()
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                if k and k != "PATH":
                    amb.setdefault(k, v)
                elif k == "PATH" and v:
                    amb["PATH"] = v + ":" + amb.get("PATH", "")
    except OSError:
        pass
    amb["PATH"] = "/hive/sbin:/hive/bin:" + amb.get("PATH", "")
    return amb


def sh(args, timeout=600, cwd=None):
    amb = ambiente_hive()
    if len(args) > 1 and args[0] == "miner" and args[1] in ("start", "restart") and shutil.which("systemd-run"):
        # 30/12: o minerador iniciado aqui ficava no grupo do servico (oneshot) e o systemd o matava quando o servico acabava.
        # Em um "scope" proprio ele sobrevive ao fim deste servico.
        args = ["systemd-run", "--scope", "--quiet"] + list(args)
    r = subprocess.run(args, cwd=cwd, env=amb, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr)[-300:]


def telegram(msg):
    try:
        import notifica
        return notifica.enviar(msg)
    except Exception:
        pass
    url = "https://api.telegram.org/bot%s/sendMessage" % os.environ.get("TELEGRAM_TOKEN", "")
    dados = urllib.parse.urlencode({"chat_id": os.environ.get("TELEGRAM_CHAT_ID", ""),
                                    "text": ("[%s] " % NOME_RIG + msg)[:3900]}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(url, data=dados), timeout=30)
    except Exception as e:  # nao mostrar a excecao: a URL tem o token
        print("Falha no Telegram (%s)" % type(e).__name__)


def ler_khs():
    try:
        return float(open(RUN + "/khs").read().strip() or 0)
    except Exception:
        return 0.0


def ler_pot():
    try:
        d = json.load(open(RUN + "/gpu-stats.json"))
        tot = 0.0
        for x in d.get("power", []):
            try:
                tot += float(x)
            except Exception:
                pass
        return tot
    except Exception:
        return 0.0


# ---------- estado ----------
def ler_estado():
    try:
        with open(ESTADO) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def gravar_estado(e):
    os.makedirs(PASTA, exist_ok=True)
    tmp = ESTADO + ".tmp"
    with open(tmp, "w") as f:
        json.dump(e, f, indent=1)
    os.replace(tmp, ESTADO)


def num(v):
    return tuple(int(x) for x in v.split("."))


def fmt(x, casas=2):
    return ("%." + str(casas) + "f") % x if casas else "%d" % round(x)


def pt(x, casas=2):
    return fmt(x, casas).replace(".", ",")


def pct(novo, velho):
    return (novo / velho - 1) * 100 if velho else 0.0


# ---------- versoes ----------
def versao_da_url(u):
    m = re.search(r"-v?(\d+(?:\.\d+)+)\.tar\.gz", os.path.basename(u or ""))
    return m.group(1) if m else None


def url_instalada(nome):
    try:
        return open("%s/downloads/%s.url" % (CUSTOM_DIR, AUTO[nome]["dir"])).read().strip()
    except OSError:
        return None


def versao_instalada(nome, estado):
    if nome == "srbminer":
        v = versao_srb() or pasta_srb()   # v17: sem o srbminer rodando (CPU em XMR), vale a pasta instalada
        if v:
            return v
    if nome == "xmrig":
        v = versao_xmrig()
        if v:
            return v
    if nome in AUTO:
        v = versao_da_url(url_instalada(nome))
        if v:
            return v
    return estado.get("instalada", {}).get(nome)


def ultima_estavel(repo, padrao_asset=None):
    """Maior versao estavel (ignora pre-release e rascunho; se pedir pacote, so as que o tem)."""
    rels = http_json("https://api.github.com/repos/%s/releases?per_page=15" % repo)
    melhor = None
    for r in rels:
        if r.get("draft") or (r.get("prerelease") and not INCLUIR_PRE):
            continue
        m = VER.search(r.get("tag_name", ""))
        if not m:
            continue
        url = None
        if padrao_asset:
            for a in r.get("assets", []):
                if re.search(padrao_asset, a.get("name", "")):
                    url = a.get("browser_download_url")
                    break
            if not url:
                continue
        v = m.group(1)
        if melhor is None or num(v) > num(melhor["versao"]):
            melhor = {"versao": v, "tag": r["tag_name"], "notas": (r.get("body") or "").strip(), "url": url}
    return melhor


def limpar_notas(txt, n=4):
    txt = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", txt)
    txt = re.sub(r"https?://\S+", "", txt).replace("**", "").replace("`", "")
    linhas = [l.strip(" *-#|\t") for l in txt.splitlines() if l.strip(" *-#|\t")]
    return " | ".join(l[:110] for l in linhas[:n])


# ---------- configuracao do Hive ----------
def miner_ativo():
    try:
        txt = open(HIVE_CFG + "/wallet.conf").read()
    except OSError:
        return None
    m = re.search(r'^CUSTOM_MINER="?([^"\n]*)"?', txt, re.M)
    return m.group(1) if m else None


def _perfil_usa(path, pasta):
    """True se o CUSTOM_MINER do perfil e a pasta do minerador que esta sendo atualizado."""
    try:
        m = re.search(r'^CUSTOM_MINER=["\']?([^"\'\n]*)', open(path).read(), re.M)
        return bool(m) and m.group(1).strip() == pasta
    except Exception:
        return False


def trocar_url_conf(path, novo):
    txt = open(path).read()
    n = re.sub(r'^(CUSTOM_INSTALL_URL=)(["\']?)[^"\'\n]*\2', lambda m: m.group(1) + m.group(2) + novo + m.group(2),
               txt, count=1, flags=re.M)
    if novo not in n:
        return False
    if n != txt:
        open(path, "w").write(n)
    return True


def ultima_troca_bot():
    try:
        return float(json.load(open(BOT_ESTADO)).get("ultima_troca", 0))
    except Exception:
        return 0.0


# ---------- medicao ----------
def amostrar(n, passo=20):
    lst = []
    for i in range(n):
        lst.append((ler_khs(), ler_pot()))
        if i < n - 1:
            dormir(passo)
    return lst


def media(lst):
    ks = [k for k, _ in lst if k > 0]
    ps = [p for _, p in lst if p > 0]
    return (sum(ks) / len(ks) if ks else 0.0, sum(ps) / len(ps) if ps else 0.0)


def esperar_subir(max_s):
    t0 = agora()
    ok = 0
    while agora() - t0 < max_s:
        ok = ok + 1 if ler_khs() > 0 else 0
        if ok >= 3:
            return int(agora() - t0)
        dormir(30)
    return None


LOG_ARQ = os.path.join(PASTA, "vigia.log")


def log(msg):
    try:
        with open(LOG_ARQ, "a") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def reiniciar():
    """miner restart; se em 60 s a GPU nao voltou a minerar, tenta miner start (ate 3 vezes)."""
    rc, out = sh(["miner", "restart"], timeout=240)
    log("miner restart rc=%s %s" % (rc, " ".join(out.split())[-120:]))
    for i in range(3):
        for _ in range(3):
            dormir(20)
            if ler_khs() > 0:
                return rc, out
        rc, out = sh(["miner", "start"], timeout=240)
        log("retry %d: miner start rc=%s %s" % (i + 1, rc, " ".join(out.split())[-120:]))
    return rc, out


def estabilizar(seg):
    """Espera seg segundos vigiando a GPU. Se parar (khs=0 duas vezes seguidas), tenta miner start."""
    fim = agora() + seg
    zeros = 0
    tent = 0
    while agora() < fim:
        dormir(30)
        zeros = zeros + 1 if ler_khs() <= 0 else 0
        if zeros >= 2 and tent < 3:
            tent += 1
            rc, out = sh(["miner", "start"], timeout=240)
            log("estabilizando: GPU parou, miner start (%d) rc=%s %s" % (tent, rc, " ".join(out.split())[-100:]))
            esperar_subir(600)
            fim = agora() + seg
            zeros = 0
    return tent


def shares_custom():
    """(aceitos, rejeitados) do slot do Hive que roda o minerador "custom" (MINER, MINER2 ou MINER3); (0, 0) se nao achar."""
    try:
        txt = open(RIG_CONF).read()
        slot = None
        for nome, chave in (("MINER", "miner_stats"), ("MINER2", "miner_stats2"), ("MINER3", "miner_stats3")):
            m = re.search(r"^%s=\"?([^\"\n]*)\"?" % nome, txt, re.M)
            if m and m.group(1).strip() == "custom":
                slot = chave
                break
        if not slot:
            return 0, 0
        ar = json.load(open(RUN + "/last_stat.json"))["params"][slot]["ar"]
        return int(ar[0]), int(ar[1])
    except Exception:
        return 0, 0


def medir_gpu(n=15):
    """Amostras de GPU: devolve ((khs, watts), amostras com hashrate > 0)."""
    lst = amostrar(n, 20)
    return media(lst), sum(1 for k, _ in lst if k > 0)


def instalar(nome, url, forcar=False):
    cfg = AUTO[nome]
    args = ["./custom-get", url] + (["-f"] if forcar else [])
    rc, out = sh(args, timeout=2400, cwd=CUSTOM_DIR)
    ok = rc == 0 and os.path.isdir("%s/%s" % (CUSTOM_DIR, cfg["dir"])) and url_instalada(nome) == url
    return ok, out


# ---------- atualizacao ----------
def comparacao(base, novo):
    (bk, bp), (nk, npot) = base, novo
    dh = pct(nk, bk)
    dp = pct(npot, bp)
    th = "melhorou" if dh > 1 else ("piorou" if dh < -1 else "igual")
    tp = "melhorou" if dp < -1 else ("piorou" if dp > 1 else "igual")
    linha_h = "Hashrate: %s -> %s MH/s (%s%%, %s)" % (pt(bk / 1000), pt(nk / 1000), ("%+.1f" % dh).replace(".", ","), th)
    linha_p = "Consumo: %s -> %s W (%s%%, %s)" % (fmt(bp, 0), fmt(npot, 0), ("%+.1f" % dp).replace(".", ","), tp)
    return dh, dp, linha_h, linha_p


def voltar(nome, inst, url_velha, bak, ativo, motivo, estado, nova, transitorio=False):
    cfg = AUTO[nome]
    for arq, dst in (("perfil_wallet.conf", "%s/%s/wallet.conf" % (PERFIS, cfg["perfil"] or "")),
                     ("ativo_wallet.conf", HIVE_CFG + "/wallet.conf")):
        if os.path.exists(os.path.join(bak, arq)) and (arq != "perfil_wallet.conf" or cfg["perfil"]) \
                and (arq != "ativo_wallet.conf" or ativo):
            try:
                shutil.copy2(os.path.join(bak, arq), dst)
            except OSError:
                pass
    ok, _ = instalar(nome, url_velha, forcar=True)
    if transitorio:  # falha de instalacao (rede, etc.): tenta de novo, mas so 3 vezes
        f = estado.setdefault("falhas", {})
        f[nome] = f.get(nome, 0) + 1
        if f[nome] >= 3:
            estado.setdefault("ruim", {})[nome] = nova
    else:
        estado.setdefault("ruim", {})[nome] = nova
        estado.get("falhas", {}).pop(nome, None)
    voltou = None
    if ativo:
        reiniciar()
        voltou = esperar_subir(900)
    if not ok or (ativo and voltou is None):
        telegram("ATENCAO: %s %s deu problema (%s) e NAO consegui voltar a %s direito. "
                 "A rig pode estar parada. Veja o Hive." % (nome, nova, motivo, inst))
    else:
        telegram("%s %s -> %s REVERTIDO (%s). Voltei para a versao %s%s. %s"
                 % (nome, inst, nova, motivo, inst, ", rig minerando normal" if ativo else "",
                    "Tento de novo na proxima rodada (no maximo 3 vezes)." if transitorio
                    else "Nao vou tentar de novo essa versao."))


def atualizar(nome, estado, teste=False, forcar=False):
    cfg = AUTO[nome]
    ult = ultima_estavel(cfg["repo"], cfg["asset"])
    if not ult:
        return ["%s: nenhuma versao estavel com pacote encontrada" % nome]
    inst = versao_instalada(nome, estado)
    url_velha = url_instalada(nome)
    if inst is None or not url_velha:
        return ["%s: nao sei a versao instalada (arquivo downloads/%s.url ausente)" % (nome, cfg["dir"])]
    if not forcar:
        if num(ult["versao"]) <= num(inst):
            return []
        if estado.get("ruim", {}).get(nome) == ult["versao"]:
            return []
    if teste:
        print("[teste] atualizaria %s: %s -> %s (%s)" % (nome, inst, ult["versao"], ult["url"]))
        return []
    if agora() - ultima_troca_bot() < SEM_TROCA:
        print("%s: bot trocou de moeda ha pouco, adiado" % nome)
        return []
    ativo = miner_ativo() == cfg["dir"]
    bak = os.path.join(BAK, "%s_%s" % (nome, inst))
    os.makedirs(bak, exist_ok=True)
    perfil = "%s/%s/wallet.conf" % (PERFIS, cfg["perfil"]) if cfg["perfil"] else None
    if perfil and os.path.exists(perfil):
        shutil.copy2(perfil, os.path.join(bak, "perfil_wallet.conf"))
    if ativo and os.path.exists(HIVE_CFG + "/wallet.conf"):
        shutil.copy2(HIVE_CFG + "/wallet.conf", os.path.join(bak, "ativo_wallet.conf"))
    base = None
    if ativo:
        b = media(amostrar(15, 20))
        base = b if b[0] > 0 else None
    if ativo:
        sh(["miner", "stop"], timeout=240)
    ok, out = instalar(nome, ult["url"], forcar=forcar)
    if not ok:
        voltar(nome, inst, url_velha, bak, ativo, "a instalacao falhou", estado, ult["versao"], transitorio=True)
        return []
    if perfil and os.path.exists(perfil) and _perfil_usa(perfil, cfg["dir"]):   # so mexe na URL do perfil se ele usa ESTE minerador (29/12: o supr trocava a URL do KRX que usa fckhash e o minerador nao subia)
        trocar_url_conf(perfil, ult["url"])
    notas = limpar_notas(ult["notas"]) or "(sem notas)"
    if not ativo:
        if ult["url"] and os.path.exists(HIVE_CFG + "/wallet.conf") and miner_ativo() == cfg["dir"]:
            trocar_url_conf(HIVE_CFG + "/wallet.conf", ult["url"])
        telegram("%s atualizado: %s -> %s (instalado, mas nao esta minerando agora; sera usado na proxima troca de moeda)\n%s"
                 % (nome, inst, ult["versao"], notas))
        return []
    trocar_url_conf(HIVE_CFG + "/wallet.conf", ult["url"])
    reiniciar()
    estado.get("falhas", {}).pop(nome, None)
    t = esperar_subir(cfg["espera"])
    if t is None:
        voltar(nome, inst, url_velha, bak, True, "nao voltou a minerar em %d min" % (cfg["espera"] // 60),
               estado, ult["versao"])
        return []
    estabilizar(POS_ESTAB)
    novo, bons = medir_gpu(15)
    if bons < 12:
        log("medicao suspeita (%d/15 amostras boas), repetindo" % bons)
        estabilizar(180)
        novo, bons = medir_gpu(15)
    if novo[0] <= 0:
        voltar(nome, inst, url_velha, bak, True, "hashrate zerou depois de subir", estado, ult["versao"])
        return []
    ac, rj = shares_custom()  # contadores zeram quando o minerador reinicia: valem so para a versao nova
    if ac + rj >= 20 and 100.0 * rj / (ac + rj) > REJ_MAX:
        voltar(nome, inst, url_velha, bak, True, "muitos shares rejeitados (%.0f%%: %d de %d)"
               % (100.0 * rj / (ac + rj), rj, ac + rj), estado, ult["versao"])
        return []
    if bons < 12:
        telegram("%s atualizado: %s -> %s, mas a medicao ficou INCONCLUSIVA (a rig oscilou/parou durante a medicao). "
                 "Mantive a versao nova. Hashrate agora: %s MH/s. Confira no painel.\n%s"
                 % (nome, inst, ult["versao"], pt(novo[0] / 1000), notas))
        return []
    if base is None:
        telegram("%s atualizado: %s -> %s\nVoltou a minerar em %d min, hashrate %s MH/s, consumo %s W. "
                 "Sem comparacao (antes nao estava minerando).\n%s"
                 % (nome, inst, ult["versao"], t // 60, pt(novo[0] / 1000), fmt(novo[1], 0), notas))
        return []
    dh, dp, lh, lp = comparacao(base, novo)
    razao_h, razao_p = novo[0] / base[0], (novo[1] / base[1] if base[1] else 1.0)
    if razao_h < LIM_HASH:
        voltar(nome, inst, url_velha, bak, True, "hashrate caiu %.1f%% (%s -> %s MH/s)"
               % (-dh, pt(base[0] / 1000), pt(novo[0] / 1000)), estado, ult["versao"])
        return []
    if razao_p > LIM_POT and razao_h < razao_p:
        voltar(nome, inst, url_velha, bak, True, "consumo subiu %.1f%% (%s -> %s W)"
               % (dp, fmt(base[1], 0), fmt(novo[1], 0)), estado, ult["versao"])
        return []
    telegram("%s atualizado: %s -> %s. Tudo certo.\n%s\n%s\nVoltou a minerar em %d min.\n%s"
             % (nome, inst, ult["versao"], lh, lp, t // 60, notas))
    return []


# ---------- xmrig (minerador de CPU) ----------
def local_json(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.load(r)


def ler_hs_xmrig():
    """Hashrate do xmrig (H/s) pela API local; 0 se nao responde."""
    try:
        t = local_json(XMRIG_API)["hashrate"]["total"]
        for x in (t[1], t[0], t[2]):
            if x:
                return float(x)
    except Exception:
        pass
    return 0.0


def pasta_xmrig():
    """Pasta da versao em uso (o Hive escolhe pelo nome da pasta)."""
    try:
        subs = [d for d in os.listdir(XMRIG_DIR)
                if re.fullmatch(r"\d+(?:\.\d+)+", d) and os.path.isfile(os.path.join(XMRIG_DIR, d, "xmrig"))]
    except OSError:
        return None
    return max(subs, key=num) if subs else None


def versao_xmrig():
    d = pasta_xmrig()
    if not d:
        return None
    try:
        rc, out = sh([os.path.join(XMRIG_DIR, d, "xmrig"), "--version"], timeout=20)
    except Exception:
        return None
    m = VER.search(out)
    return m.group(1) if m else None


def baixar_binario_xmrig(url, destino, nome_arq="xmrig"):
    """Baixa o pacote e grava so o arquivo nome_arq em destino. True se deu certo."""
    import tarfile, io
    req = urllib.request.Request(url, headers={"User-Agent": "vigia-versoes/2.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        dados = r.read()
    with tarfile.open(fileobj=io.BytesIO(dados), mode="r:gz") as t:
        m = next((x for x in t.getmembers() if x.isfile() and os.path.basename(x.name) == nome_arq), None)
        if not m:
            return False
        with open(destino, "wb") as f:
            f.write(t.extractfile(m).read())
    os.chmod(destino, 0o755)
    return True


def amostrar_x(n, passo=20):
    lst = []
    for i in range(n):
        lst.append((ler_khs(), ler_pot(), ler_hs_xmrig()))
        if i < n - 1:
            dormir(passo)
    return lst


def media_x(lst):
    out = []
    for i in range(3):
        v = [x[i] for x in lst if x[i] > 0]
        out.append(sum(v) / len(v) if v else 0.0)
    return tuple(out)  # (khs da GPU, watts, H/s do xmrig)


def esperar_xmrig(max_s=300):
    t0 = agora()
    while agora() - t0 < max_s:
        if ler_hs_xmrig() > 0:
            return True
        dormir(20)
    return False


def voltar_xmrig(pasta, bak, inst, nova, motivo, estado, gpu_ativa, transitorio=False):
    alvo = os.path.join(XMRIG_DIR, pasta, "xmrig")
    ok = True
    try:
        sh(["miner", "stop"], timeout=240)
        shutil.copy2(os.path.join(bak, "xmrig"), alvo + ".volta")
        os.replace(alvo + ".volta", alvo)
    except Exception:
        ok = False
    reiniciar()
    voltou = esperar_subir(1200) if gpu_ativa else 1
    if transitorio:
        f = estado.setdefault("falhas", {})
        f["xmrig"] = f.get("xmrig", 0) + 1
        if f["xmrig"] >= 3:
            estado.setdefault("ruim", {})["xmrig"] = nova
    else:
        estado.setdefault("ruim", {})["xmrig"] = nova
    if not ok or voltou is None:
        telegram("ATENCAO: xmrig %s deu problema (%s) e NAO consegui voltar a %s direito. Veja o Hive." % (nova, motivo, inst))
    else:
        telegram("xmrig %s -> %s REVERTIDO (%s). Voltei para a versao %s, rig minerando. %s"
                 % (inst, nova, motivo, inst, "Tento de novo na proxima rodada (no maximo 3 vezes)." if transitorio
                    else "Nao vou tentar de novo essa versao."))


def atualizar_xmrig(estado, teste=False, forcar=False):
    ult = ultima_estavel("xmrig/xmrig", XMRIG_ASSET)
    if not ult:
        return ["xmrig: nenhuma versao estavel com pacote encontrada"]
    pasta = pasta_xmrig()
    inst = versao_xmrig() or estado.get("instalada", {}).get("xmrig")
    if not pasta or not inst:
        return ["xmrig: nao achei o programa em %s (layout diferente?)" % XMRIG_DIR]
    if not forcar:
        if num(ult["versao"]) <= num(inst):
            return []
        if estado.get("ruim", {}).get("xmrig") == ult["versao"]:
            return []
    if teste:
        print("[teste] atualizaria xmrig: %s -> %s (%s)" % (inst, ult["versao"], ult["url"]))
        return []
    if agora() - ultima_troca_bot() < SEM_TROCA:
        print("xmrig: bot trocou de moeda ha pouco, adiado")
        return []
    alvo = os.path.join(XMRIG_DIR, pasta, "xmrig")
    bak = os.path.join(BAK, "xmrig_%s" % inst)
    os.makedirs(bak, exist_ok=True)
    gpu_ativa = ler_khs() > 0
    b = media_x(amostrar_x(9, 20))
    base = b if b[2] > 0 else None
    shutil.copy2(alvo, os.path.join(bak, "xmrig"))
    # baixa e confere ANTES de parar qualquer coisa
    novo_arq = alvo + ".novo"
    try:
        ok = baixar_binario_xmrig(ult["url"], novo_arq)
        if ok:
            rc, out = sh([novo_arq, "--version"], timeout=20)
            ok = rc == 0 and ult["versao"] in out
    except Exception:
        ok = False
    if not ok:
        try:
            os.remove(novo_arq)
        except OSError:
            pass
        f = estado.setdefault("falhas", {})
        f["xmrig"] = f.get("xmrig", 0) + 1
        if f["xmrig"] >= 3:
            estado.setdefault("ruim", {})["xmrig"] = ult["versao"]
        telegram("xmrig %s: nao consegui baixar/validar o pacote novo. Nada foi alterado (continua na %s). Tento de novo na proxima rodada."
                 % (ult["versao"], inst))
        return []
    sh(["miner", "stop"], timeout=240)
    os.replace(novo_arq, alvo)
    reiniciar()
    estado.get("falhas", {}).pop("xmrig", None)
    t = esperar_subir(1800) if gpu_ativa else 0
    if t is None:
        voltar_xmrig(pasta, bak, inst, ult["versao"], "a mineracao de GPU nao voltou em 30 min", estado, gpu_ativa)
        return []
    if not esperar_xmrig(300):
        voltar_xmrig(pasta, bak, inst, ult["versao"], "o xmrig nao voltou a minerar", estado, gpu_ativa)
        return []
    estabilizar(POS_ESTAB) if gpu_ativa else dormir(POS_ESTAB)
    lx = amostrar_x(9, 20)
    if gpu_ativa and sum(1 for x in lx if x[0] > 0) < 7:
        log("xmrig: medicao suspeita, repetindo")
        estabilizar(180)
        lx = amostrar_x(9, 20)
    n = media_x(lx)
    notas = limpar_notas(ult["notas"]) or "(sem notas)"
    if gpu_ativa and sum(1 for x in lx if x[0] > 0) < 7:
        telegram("xmrig atualizado: %s -> %s, mas a medicao ficou INCONCLUSIVA (a rig oscilou/parou). "
                 "Mantive a versao nova. Confira no painel.\n%s" % (inst, ult["versao"], notas))
        estado.setdefault("instalada", {})["xmrig"] = ult["versao"]
        return []
    if base is not None:
        if n[2] < base[2] * LIM_HASH:
            voltar_xmrig(pasta, bak, inst, ult["versao"], "hashrate da CPU caiu %.1f%% (%s -> %s kH/s)"
                         % (-pct(n[2], base[2]), pt(base[2] / 1000), pt(n[2] / 1000)), estado, gpu_ativa)
            return []
        if gpu_ativa and base[0] > 0 and n[0] < base[0] * LIM_HASH:
            voltar_xmrig(pasta, bak, inst, ult["versao"], "hashrate da GPU caiu %.1f%% (%s -> %s MH/s)"
                         % (-pct(n[0], base[0]), pt(base[0] / 1000), pt(n[0] / 1000)), estado, gpu_ativa)
            return []
    estado.setdefault("instalada", {})["xmrig"] = ult["versao"]
    if base is not None:
        dh = pct(n[2], base[2])
        th = "melhorou" if dh > 1 else ("piorou" if dh < -1 else "igual")
        linhas = "CPU (XMR): %s -> %s kH/s (%s%%, %s)" % (pt(base[2] / 1000), pt(n[2] / 1000), ("%+.1f" % dh).replace(".", ","), th)
        if gpu_ativa and base[0] > 100:
            dg = pct(n[0], base[0])
            linhas += "\nGPU (KRX): %s -> %s MH/s (%s%%)" % (pt(base[0] / 1000), pt(n[0] / 1000), ("%+.1f" % dg).replace(".", ","))
    else:
        linhas = "CPU (XMR): %s kH/s (sem comparacao, antes nao estava minerando)" % pt(n[2] / 1000)
    telegram("xmrig atualizado: %s -> %s. Tudo certo.\n%s\nO Hive reinicia tudo junto, tudo voltou a minerar em %d min.\n%s"
             % (inst, ult["versao"], linhas, (t or 0) // 60, notas))
    return []


# ---------- SRBMiner (rig com PRL na GPU 2) ----------
def pasta_srb():
    try:
        with open(SRB_DIR + "/h-manifest.conf") as f:
            for lin in f:
                m = re.match(r'\s*MINER_LATEST_VER="?(\d+(?:\.\d+)+)', lin)
                if m and os.path.isfile(os.path.join(SRB_DIR, m.group(1), SRB_BIN)):
                    return m.group(1)
    except OSError:
        pass
    try:
        subs = [d for d in os.listdir(SRB_DIR)
                if re.fullmatch(r"\d+(?:\.\d+)+", d) and os.path.isfile(os.path.join(SRB_DIR, d, SRB_BIN))]
    except OSError:
        return None
    return max(subs, key=num) if subs else None


def srb_rodando():
    try:
        rc, _ = sh(["pgrep", "-x", SRB_BIN], timeout=10)
        return rc == 0
    except Exception:
        return False


def ler_hs_srb():
    """Hashrate total das GPUs no SRBMiner (H/s) pela API local; 0 se nao responde."""
    try:
        d = local_json(SRB_API)
    except Exception:
        return 0.0
    tot = 0.0
    for alg in (d.get("algorithms") or []):
        h = alg.get("hashrate") or {}
        g = h.get("gpu") or {}
        v = g.get("total") or h.get("total") or 0
        try:
            tot += float(v)
        except (TypeError, ValueError):
            pass
    return tot


def versao_srb():
    try:
        v = local_json(SRB_API).get("miner_version")
        return v if v and VER.search(v) else None
    except Exception:
        return None


def fmt_hs(h):
    for un, f in (("TH/s", 1e12), ("GH/s", 1e9), ("MH/s", 1e6), ("kH/s", 1e3)):
        if h >= f:
            return "%s %s" % (pt(h / f), un)
    return "%s H/s" % pt(h)


def amostrar_srb(n, passo=20):
    lst = []
    for i in range(n):
        lst.append((ler_khs(), ler_pot(), ler_hs_srb()))
        if i < n - 1:
            dormir(passo)
    return lst


def esperar_srb(max_s=300):
    t0 = agora()
    while agora() - t0 < max_s:
        if ler_hs_srb() > 0:
            return True
        dormir(20)
    return False


def voltar_bin(nome, alvo, bak_arq, inst, nova, motivo, estado, gpu_ativa, reiniciar_antes=True):
    ok = True
    try:
        sh(["miner", "stop"], timeout=240)
        shutil.copy2(bak_arq, alvo + ".volta")
        os.replace(alvo + ".volta", alvo)
    except Exception:
        ok = False
    reiniciar()
    voltou = esperar_subir(1200) if gpu_ativa else 1
    estado.setdefault("ruim", {})[nome] = nova
    if not ok or voltou is None:
        telegram("ATENCAO: %s %s deu problema (%s) e NAO consegui voltar a %s direito. Veja o Hive." % (nome, nova, motivo, inst))
    else:
        telegram("%s %s -> %s REVERTIDO (%s). Voltei para a versao %s, rig minerando. Nao vou tentar de novo essa versao."
                 % (nome, inst, nova, motivo, inst))


def atualizar_srb(estado, teste=False, forcar=False):
    pasta = pasta_srb()
    if not pasta:
        if teste:
            print("srbminer: nao esta instalado aqui, nada a fazer")
        return []
    ult = ultima_estavel("doktor83/SRBMiner-Multi", SRB_ASSET)
    if not ult:
        return ["srbminer: nenhuma versao estavel com pacote encontrada"]
    inst = versao_instalada("srbminer", estado)
    if not inst:
        return ["srbminer: nao sei a versao instalada (use --marcar srbminer VERSAO)"]
    if not forcar:
        if num(ult["versao"]) <= num(inst):
            if teste:
                print("srbminer: instalada %s, ultima %s (sem novidade)" % (inst, ult["versao"]))
            return []
        if estado.get("ruim", {}).get("srbminer") == ult["versao"]:
            return []
    if teste:
        print("[teste] atualizaria srbminer: %s -> %s (%s)" % (inst, ult["versao"], ult["url"]))
        return []
    if agora() - ultima_troca_bot() < SEM_TROCA:
        print("srbminer: bot trocou de moeda ha pouco, adiado")
        return []
    alvo = os.path.join(SRB_DIR, pasta, SRB_BIN)
    bak_dir = os.path.join(BAK, "srbminer_%s" % inst)
    os.makedirs(bak_dir, exist_ok=True)
    bak_arq = os.path.join(bak_dir, SRB_BIN)
    shutil.copy2(alvo, bak_arq)
    rodando = srb_rodando()
    gpu_ativa = ler_khs() > 0
    base = None
    if rodando:
        b = media_x(amostrar_srb(9, 20))
        base = b if b[2] > 0 else None
    novo_arq = alvo + ".novo"
    try:
        ok = baixar_binario_xmrig(ult["url"], novo_arq, SRB_BIN)
        if ok:
            with open(novo_arq, "rb") as f:
                ok = f.read(4) == b"\x7fELF" and os.path.getsize(novo_arq) > 5000000
    except Exception:
        ok = False
    if not ok:
        try:
            os.remove(novo_arq)
        except OSError:
            pass
        f_ = estado.setdefault("falhas", {})
        f_["srbminer"] = f_.get("srbminer", 0) + 1
        if f_["srbminer"] >= 3:
            estado.setdefault("ruim", {})["srbminer"] = ult["versao"]
        telegram("srbminer %s: nao consegui baixar/validar o pacote novo. Nada foi alterado (continua na %s). Tento de novo na proxima rodada."
                 % (ult["versao"], inst))
        return []
    notas = limpar_notas(ult["notas"]) or "(sem notas)"
    if not rodando:
        os.replace(novo_arq, alvo)
        estado.setdefault("instalada", {})["srbminer"] = ult["versao"]
        estado.get("falhas", {}).pop("srbminer", None)
        telegram("srbminer atualizado: %s -> %s (instalado, mas nao esta minerando agora; sera usado na proxima troca de moeda)\n%s"
                 % (inst, ult["versao"], notas))
        return []
    sh(["miner", "stop"], timeout=240)
    os.replace(novo_arq, alvo)
    reiniciar()
    estado.get("falhas", {}).pop("srbminer", None)
    t = esperar_subir(1800) if gpu_ativa else 0
    if t is None:
        voltar_bin("srbminer", alvo, bak_arq, inst, ult["versao"], "a mineracao de GPU nao voltou em 30 min", estado, gpu_ativa)
        return []
    if not esperar_srb(300):
        voltar_bin("srbminer", alvo, bak_arq, inst, ult["versao"], "o srbminer nao voltou a minerar", estado, gpu_ativa)
        return []
    estabilizar(POS_ESTAB)
    lx = amostrar_srb(9, 20)
    if gpu_ativa and sum(1 for x in lx if x[0] > 0) < 7:
        log("srbminer: medicao suspeita, repetindo")
        estabilizar(180)
        lx = amostrar_srb(9, 20)
    n = media_x(lx)
    if gpu_ativa and sum(1 for x in lx if x[0] > 0) < 7:
        estado.setdefault("instalada", {})["srbminer"] = ult["versao"]
        telegram("srbminer atualizado: %s -> %s, mas a medicao ficou INCONCLUSIVA (a rig oscilou/parou). "
                 "Mantive a versao nova. Confira no painel.\n%s" % (inst, ult["versao"], notas))
        return []
    if base is not None:
        if n[2] < base[2] * LIM_HASH:
            voltar_bin("srbminer", alvo, bak_arq, inst, ult["versao"],
                       "hashrate do SRBMiner caiu %.1f%% (%s -> %s)" % (-pct(n[2], base[2]), fmt_hs(base[2]), fmt_hs(n[2])),
                       estado, gpu_ativa)
            return []
        if gpu_ativa and base[0] > 0 and n[0] < base[0] * LIM_HASH:
            voltar_bin("srbminer", alvo, bak_arq, inst, ult["versao"],
                       "hashrate da GPU caiu %.1f%% (%s -> %s MH/s)" % (-pct(n[0], base[0]), pt(base[0] / 1000), pt(n[0] / 1000)),
                       estado, gpu_ativa)
            return []
    estado.setdefault("instalada", {})["srbminer"] = ult["versao"]
    if base is not None:
        dh = pct(n[2], base[2])
        th = "melhorou" if dh > 1 else ("piorou" if dh < -1 else "igual")
        linhas = "SRBMiner: %s -> %s (%s%%, %s)" % (fmt_hs(base[2]), fmt_hs(n[2]), ("%+.1f" % dh).replace(".", ","), th)
        if base[1] > 0 and n[1] > 0:
            linhas += "\nConsumo: %s -> %s W" % (fmt(base[1], 0), fmt(n[1], 0))
    else:
        linhas = "SRBMiner: %s (sem comparacao)" % fmt_hs(n[2])
    telegram("srbminer atualizado: %s -> %s. Tudo certo.\n%s\nO Hive reinicia tudo junto, tudo voltou a minerar em %d min.\n%s"
             % (inst, ult["versao"], linhas, (t or 0) // 60, notas))
    return []


# ---------- so aviso ----------
def avisar(nome, estado, teste=False):
    repo = SO_AVISO[nome]
    ult = ultima_estavel(repo)
    if not ult:
        return None, ["%s: nenhuma versao estavel encontrada" % nome]
    inst = versao_instalada(nome, estado)
    if inst is None:
        return None, ["%s: nao sei a versao instalada (use --marcar %s VERSAO)" % (nome, nome)]
    av = estado.setdefault("avisado", {})
    if num(ult["versao"]) > num(inst) and av.get(nome) != ult["versao"]:
        av[nome] = ult["versao"]
        return "%s: %s -> %s\n   %s" % (nome, inst, ult["versao"], limpar_notas(ult["notas"]) or "(sem notas)"), []
    if teste:
        print("%s: instalada %s, ultima %s (sem novidade)" % (nome, inst, ult["versao"]))
    return None, []


def rodar(perfil, teste=False, forcar=None):
    if not teste and not forcar:
        for t in TRAVAS:
            if os.path.exists(t):
                print("trava %s existe (teste/manutencao em andamento), nao atualizo agora" % os.path.basename(t))
                return [], []
    estado = ler_estado()
    estado.setdefault("auto", {})
    novas, erros = [], []
    for nome in POR_RIG[perfil]:
        try:
            if nome in AUTO:
                if forcar and forcar != nome:
                    continue
                if not estado["auto"].get(nome, True) and not forcar:
                    # automatico desligado: so avisa
                    ult = ultima_estavel(AUTO[nome]["repo"], AUTO[nome]["asset"])
                    inst = versao_instalada(nome, estado)
                    av = estado.setdefault("avisado", {})
                    if ult and inst and num(ult["versao"]) > num(inst) and av.get(nome) != ult["versao"]:
                        av[nome] = ult["versao"]
                        novas.append("%s: %s -> %s" % (nome, inst, ult["versao"]))
                    continue
                erros += atualizar(nome, estado, teste=teste, forcar=bool(forcar))
                if not teste:
                    gravar_estado(estado)
            elif nome == "xmrig" and estado["auto"].get("xmrig", True) and (not forcar or forcar == "xmrig"):
                erros += atualizar_xmrig(estado, teste=teste, forcar=bool(forcar))
                if not teste:
                    gravar_estado(estado)
            elif nome == "srbminer" and estado["auto"].get("srbminer", True) and (not forcar or forcar == "srbminer"):
                erros += atualizar_srb(estado, teste=teste, forcar=bool(forcar))
                if not teste:
                    gravar_estado(estado)
            elif not forcar:
                msg, er = avisar(nome, estado, teste=teste)
                if msg:
                    novas.append(msg)
                erros += er
        except Exception as e:
            erros.append("%s: erro (%s)" % (nome, type(e).__name__))
    if novas and not teste:
        telegram("Versao nova (so aviso, nada foi instalado):\n" + "\n".join(novas))
    elif novas:
        print("\n".join(novas))
    if erros and not teste:
        h = "|".join(erros)
        if estado.get("erros_hash") != h:  # nao repetir o mesmo erro toda hora
            telegram("Vigia de versoes: problema\n" + "\n".join(erros))
            estado["erros_hash"] = h
    elif not erros:
        estado.pop("erros_hash", None)
    if erros and teste:
        print("\n".join(erros))
    if not teste:
        gravar_estado(estado)
    return novas, erros


def travar():
    os.makedirs(PASTA, exist_ok=True)
    f = open(os.path.join(PASTA, "vigia.lock"), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("outra execucao em andamento, saindo")
        sys.exit(0)
    return f


def main(a):
    if "--marcar" in a and len(a) > a.index("--marcar") + 2:
        i = a.index("--marcar")
        e = ler_estado()
        e.setdefault("instalada", {})[a[i + 1]] = a[i + 2]
        gravar_estado(e)
        print("ok:", a[i + 1], a[i + 2])
        return
    if "--auto" in a and len(a) > a.index("--auto") + 2:
        i = a.index("--auto")
        e = ler_estado()
        e.setdefault("auto", {})[a[i + 1]] = a[i + 2] == "on"
        gravar_estado(e)
        print("ok: auto", a[i + 1], a[i + 2])
        return
    perfil = a[a.index("--perfil") + 1] if "--perfil" in a else "rig1"
    forcar = a[a.index("--forcar") + 1] if "--forcar" in a else None
    lock = travar()
    rodar(perfil, teste="--teste" in a, forcar=forcar)
    lock.close()


if __name__ == "__main__":
    main(sys.argv[1:])
