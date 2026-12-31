#!/usr/bin/env python3
# cpu_switcher.py v17 (margem 10%, 6 h entre trocas) ; v16 (30/12: as 3 moedas em igualdade, sem regra especial de saida do Xelis) ; v15 (29/12: troca so apos 3 verificacoes seguidas, 1 h entre trocas) ; v14 (29/12: decide pela media de 6 medidas; sai do Xelis so com 7% a mais) ; v13 (28/12: margem minima 20%, intervalo minimo 3 h, sai do Xelis so quando ele deixa de ser melhor) ; v12 (Xelis tambem na Bancada: MINER2 xmrig-new <-> custom SRBMiner) - troca a moeda da CPU (XMR / Tari) pela que rende mais, com margem e trava de tempo.
# Nao imprime nem guarda carteira/usuario. So muda a linha do pool (XMRIG_NEW_URL) e o rotulo META do wallet.conf.
import math, json, os, re, sys, time, shutil, subprocess, urllib.request

P = lambda k, d: os.environ.get(k, d)
WALLET = P("SW_WALLET", "/hive-config/wallet.conf")
CFG    = P("SW_CFG", "/home/user/cpu_sw.json")
EST    = P("SW_EST", "/home/user/cpu_sw_estado.json")
STATS  = P("SW_STATS", "/run/hive/last_stat.json")
MINER  = P("SW_MINER", "miner")
API    = P("SW_API", "https://whattomine.com/coins")
BENCH  = P("SW_BENCH", "/home/user/bench/RUNNING")
LOG    = P("SW_LOG", "/home/user/cpu_sw.log")
ESPERA = int(P("SW_ESPERA", "20"))          # segundos entre leituras ao confirmar a troca
TEMPO_OK = int(P("SW_TEMPO_OK", "240"))     # quanto esperar para confirmar hash>0 apos a troca
TEMPO_GPU = int(P("SW_TEMPO_GPU", "480"))
TEMPO_SHARE = int(P("SW_TEMPO_SHARE", "1500"))  # 25 min: sem share aceito -> volta

# moedas que o xmrig-new faz (mesmo minerador, so troca o pool)
COINS = {
    "xmr": {"id": "101-xmr-randomx",    "url": "xmr-br.kryptex.network:7029", "urls": ["xmr-br.kryptex.network:7029", "xmr.kryptex.network:7029"], "nome": "Monero (XMR)", "taxa": 0.01, "prio": 1},
    "xtm": {"id": "448-xtm-tarirandomx", "url": "xtm-rx.kryptex.network:7038", "urls": ["xtm-rx.kryptex.network:7038"], "nome": "Tari (XTM)",   "taxa": 0.01, "prio": 1},
    # Xelis: outro minerador (SRBMiner, so CPU). Muda MINER no rig.conf e o bloco SRBMINER_* no wallet.conf.
    "xel": {"id": "459-xel-xelishashv3", "url": "xel-br.kryptex.network:7019", "urls": ["xel-br.kryptex.network:7019"], "nome": "Xelis (XEL)", "taxa": 0.015, "prio": 2,
            "srb": True, "ratio": 0.86, "ruim_h": 24, "tempo_share": 2400},
}
MARGEM_MIN = 0.10          # v17 (30/12): margem fixa de 10% (~R$0,10/dia por rig) para qualquer par; vale mais que o valor salvo em cpu_sw.json
MIN_TROCA_MIN = 1800      # v18 (31/12): so 30 min de piso entre trocas; quem decide e a conta por rig abaixo (antes eram 6 h fixas)
# v18: regra individual por rig. Trocar de moeda reinicia o minerador da rig inteira (GPU tambem): durante a parada a rig nao ganha nada.
# So troca se o ganho esperado em HORIZ_H horas for pelo menos K_PERDA vezes o que se perde na parada. PARADA_MIN = tempo real de parada
# (mediana medida no historico do bot em 31/12: Rig 1 = 4 min, Rigs 2 e 3 = ate 3 min, limitado pela leitura de ~3 min); rigs de CPU: 3 min (a medir).
# GPU_BTC_DIA = receita aproximada da GPU da rig (BTC/dia, 31/12; so para calcular a perda). Etiqueta desconhecida: 3 min e sem GPU.
HORIZ_H = 6.0; K_PERDA = 2.0
MIN_TROCA_CPU_MIN = 3600   # v19: rigs so de CPU esperam 1 h entre trocas (os precos de Monero e Tari oscilam ~5% a cada 10 min)
N_MED = 6; MIN_LEITURAS = 4; JANELA_MED = 4200   # v19: decide pela media das ultimas 6 leituras (~1 h); sem pelo menos 4, nao troca
# v19: hash do Xelis / hash RandomX medido nos testes de 31/12 (CPU da rig com GPU). Antes valia 0,86 para todas e subestimava Rigs 1 e 3.
XEL_RATIO = {"1cd87b97f5cba440": 1.05, "1951cc2b86b546b4": 0.88, "ad6ad2d2339ad2c9": 1.08}
def ratio_de(c):
    if c == "xel": return XEL_RATIO.get(minha_tag(), COINS["xel"].get("ratio", 1.0))
    return COINS[c].get("ratio", 1.0) if c in COINS else 1.0
def suaviza(est, sc, t):
    """junta a leitura de agora ao historico (so ~1 h) e devolve (media por moeda, n leituras)"""
    H = [x for x in est.get("sc_hist", []) if isinstance(x, dict) and t - x.get("t", 0) < JANELA_MED]
    H.append({"t": t, "sc": {c: v for c, v in sc.items()}}); H = H[-N_MED:]
    est["sc_hist"] = H
    med = {}
    for c in sc:
        v = [x["sc"][c] for x in H if x["sc"].get(c, 0) > 0]
        if v: med[c] = sum(v) / len(v)
    est["score_med"] = med; est["n_med"] = len(H)
    return med, len(H)
PARADA_MIN = {"1cd87b97f5cba440": 4.0, "1951cc2b86b546b4": 3.0, "ad6ad2d2339ad2c9": 3.0}
GPU_BTC_DIA = {"1cd87b97f5cba440": 5.2e-5, "1951cc2b86b546b4": 4.1e-5, "ad6ad2d2339ad2c9": 2.0e-6, "665c77f47c195f5d": 1.3e-6}
def vale_trocar(tag, sc, atual, melhor):
    """(ok, texto): ganho esperado em HORIZ_H h >= K_PERDA x perda da parada. Valores em BTC/dia."""
    ganho_h = (sc[melhor] - sc[atual]) / 24.0
    perda = PARADA_MIN.get(tag, 3.0) * (sc[atual] + GPU_BTC_DIA.get(tag, 0.0)) / 1440.0
    if ganho_h <= 0: return False, "sem ganho"
    paga_h = perda / ganho_h
    return ganho_h * HORIZ_H >= K_PERDA * perda, "troca se paga em %.1f h (limite %.1f h)" % (paga_h, HORIZ_H / K_PERDA)
VOTOS = 3                  # v15: verificacoes seguidas a favor da mesma moeda (a cada ~10 min)
RIG = P("RIG_CONF", "/hive-config/rig.conf")
PADRAO = {"ativo": True, "margem": 0.15, "min_troca_s": 3600, "moedas": ["xmr", "xtm"],
          "hs": {}, "casa": "xmr"}

def agora(): return int(time.time())
def log(m):
    try:
        with open(LOG, "a") as f: f.write(time.strftime("%F %T ") + m + "\n")
        if os.path.getsize(LOG) > 300000:
            os.replace(LOG, LOG + ".1")
    except Exception: pass
def notifica(m):
    try:
        sys.path.insert(0, P("SW_NOTIFICA_DIR", "/home/user"))
        import notifica
        notifica.enviar(m)
    except Exception as e: log("notifica falhou: %s" % type(e).__name__)
def jload(p, d):
    try:
        with open(p) as f: return json.load(f)
    except Exception: return json.loads(json.dumps(d))
def jsave(p, o):
    t = p + ".tmp"
    with open(t, "w") as f: json.dump(o, f)
    os.replace(t, p)

def wtm(cid):
    r = urllib.request.Request("%s/%s.json" % (API, cid), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(r, timeout=20) as x: return json.loads(x.read())
def btc_dia(hs, d, taxa):
    bt = float(d["block_time"]); nh = float(d["nethash"])
    rew = (float(d["block_reward"]) + float(d.get("block_reward24", d["block_reward"]))) / 2
    rate = (float(d["exchange_rate"]) + float(d.get("exchange_rate3", d["exchange_rate"]))) / 2
    if bt <= 0 or nh <= 0: raise ValueError("dados ruins")
    return hs * 86400.0 / bt * rew / nh * rate * (1 - taxa)

def _rig_var(nome):
    try: t = open(RIG).read()
    except Exception: return None
    m = re.search(r'^%s=(.*)$' % nome, t, re.M)
    return m.group(1).strip().strip('"\'') if m else ""

CUSTOM_DIR = P("SW_CUSTOM_DIR", "/hive/miners/custom/srbminer_custom")
CUSTOM_URL_FIXA = "https://github.com/doktor83/SRBMiner-Multi/releases/download/4.0.0/srbminer_custom-4.0.0.tar.gz"
CUSTOM_URL_ARQ = P("SW_CUSTOM_URL_ARQ", "/hive/miners/custom/downloads/srbminer_custom.url")

def custom_url():
    """Link do pacote custom: o que o atualizador (vigia_versoes) instalou por ultimo; se nao der, o fixo."""
    try:
        u = open(CUSTOM_URL_ARQ).read().strip()
        if re.fullmatch(r"https://github\.com/doktor83/SRBMiner-Multi/releases/download/[0-9][^/\s]*/srbminer_custom-[0-9][0-9.]*\.tar\.gz", u):
            return u
    except Exception: pass
    return CUSTOM_URL_FIXA

def bancada_xel():
    """Bancada: SRBMiner (GPU) e MINER, a CPU e o MINER2 (xmrig-new, ou o SRBMiner custom quando em Xelis). Precisa do pacote custom instalado."""
    return _rig_var("MINER") == "srbminer" and _rig_var("MINER2") in ("xmrig-new", "custom") and os.path.isdir(CUSTOM_DIR)

def custom_xel_ativo():
    try: t = open(WALLET).read()
    except Exception: return False
    return _rig_var("MINER2") == "custom" and bool(re.search(r'^CUSTOM_USER_CONFIG="[^"]*xelishashv3', t, re.M))

# v17: rigs com GPU (MINER=custom da GPU, MINER2=xmrig-new no CPU). Xelis la roda no SRBMiner do Hive como MINER2 ("--disable-gpu").
# So mexe nas rigs liberadas (etiqueta = sha256("rigs-v50:"+hostname)[:16], igual ao canal de patches). Liberacao por rig:
GPU_LIBERADAS = ("ad6ad2d2339ad2c9", "1951cc2b86b546b4", "1cd87b97f5cba440")     # Rig 3 (ok 31/12), Rig 2 (ok 31/12 05:00), Rig 1 (31/12 05:20); troca automatica segue desligada: GPU_AUTO vazio
GPU_AUTO = ("ad6ad2d2339ad2c9", "1951cc2b86b546b4", "1cd87b97f5cba440")   # 31/12 07:00: troca automatica ligada nas Rigs 3, 2 e 1 (user autorizou 22:46; testadas XMR<->XEL em todas, XMR<->XTM na Rig 3)
SRB_DIR_HIVE = P("SW_SRB_DIR", "/hive/miners/srbminer")
def minha_tag():
    import hashlib, socket
    return hashlib.sha256(("rigs-v50:" + socket.gethostname()).encode()).hexdigest()[:16]
PERFIL_POOLS = P("SW_PERFIL_POOLS", "/home/user/perfis/moedas_cpu/wallet.conf")
def garante_pools():
    """A guarda de carteiras tambem le /home/user/perfis/*/wallet.conf. Grava aqui os pools FIXOS do Kryptex que este trocador usa
    (so nomes de pool, nenhuma carteira), para que um unico /aprovar cubra XMR, Tari e Xelis e a troca de moeda nao gere alerta de
    'pool novo' (que para a rig em 60 min sem resposta). Devolve True se gravou algo novo."""
    L = []; i = 0
    for k, v in COINS.items():
        for u in v["urls"]:
            i += 1; L.append('MOEDA_%s_%d_URL="%s"' % (k.upper(), i, u))
    txt = "\n".join(L) + "\n"
    try:
        if open(PERFIL_POOLS).read() == txt: return False
    except Exception: pass
    os.makedirs(os.path.dirname(PERFIL_POOLS), exist_ok=True)
    with open(PERFIL_POOLS + ".tmp", "w") as f: f.write(txt)
    os.replace(PERFIL_POOLS + ".tmp", PERFIL_POOLS)
    log("gravei a lista de pools do Kryptex em perfis/moedas_cpu (precisa de /aprovar na guarda de carteiras)")
    return True

def gpu_rig():
    """rig com GPU num minerador proprio (custom/outro) e o CPU como MINER2"""
    return _rig_var("MINER") not in ("", None, "xmrig-new", "srbminer") and _rig_var("MINER2") in ("xmrig-new", "srbminer")
def gpu_liberada():
    return gpu_rig() and (minha_tag() in GPU_LIBERADAS)
def srb_pasta():
    """pasta da versao do SRBMiner do Hive (MINER_LATEST_VER do manifesto) so se o binario existe la; senao None"""
    try:
        t = open(SRB_DIR_HIVE + "/h-manifest.conf", errors="replace").read()
        m = re.search(r'^MINER_LATEST_VER=?"?([0-9][0-9.]*)', t, re.M)
        if m and os.path.isfile(os.path.join(SRB_DIR_HIVE, m.group(1), "SRBMiner-MULTI")): return m.group(1)
    except Exception: pass
    return None
def srb_versao():
    v = srb_pasta()
    return tuple(int(x) for x in v.split(".") if x.isdigit()) if v else (0,)
def srb_manifesto():
    """versao do SRBMiner no manifesto do Hive (tupla); o Hive baixa o pacote sozinho na 1a vez que o minerador sobe"""
    try:
        t = open(SRB_DIR_HIVE + "/h-manifest.conf", errors="replace").read()
        m = re.search(r'^MINER_LATEST_VER=?"?([0-9][0-9.]*)', t, re.M)
        return tuple(int(x) for x in m.group(1).split(".") if x.isdigit()) if m else (0,)
    except Exception: return (0,)
def gpu_xel_ok():
    """Xelis no SRBMiner do Hive (MINER2): manifesto >= 3.0 (o binario pode ainda nao estar baixado; se nao subir, a troca desfaz sozinha)"""
    return gpu_liberada() and max(srb_versao(), srb_manifesto()) >= (3, 0)

def xel_possivel():
    """Xelis: rig so de CPU com xmrig-new como unico minerador, ou Bancada (SRBMiner custom no lugar do xmrig)"""
    return (_rig_var("MINER") == "xmrig-new" and not _rig_var("MINER2")) or bancada_xel() or gpu_xel_ok()

def coin_atual():
    try: t = open(WALLET).read()
    except Exception: return None
    if custom_xel_ativo(): return "xel"
    if gpu_rig() and _rig_var("MINER2") == "srbminer" and re.search(r'^SRBMINER_ALGO="?xelishashv3', t, re.M): return "xel"
    if _rig_var("MINER") == "srbminer" and not _rig_var("MINER2"):
        ma = re.search(r'^SRBMINER_ALGO="?([A-Za-z0-9_]*)"?', t, re.M)
        if ma and ma.group(1) == "xelishashv3": return "xel"
    m = re.search(r'^XMRIG_NEW_URL="([^"]*)"', t, re.M)
    if not m: return None
    primeira = m.group(1).strip().splitlines()[0] if m.group(1).strip() else ""
    p = primeira.strip()
    for k, v in COINS.items():
        if v["url"] == p: return k
    # outras regioes do mesmo pool Kryptex (ex.: xmr.kryptex.network:7029, xmr-us...:7029)
    if re.fullmatch(r"xmr[a-z-]*\.kryptex\.network:7029", p): return "xmr"
    if re.fullmatch(r"xtm-rx[a-z-]*\.kryptex\.network:7038", p): return "xtm"
    return "outro"

def _blocos():
    try: p = json.load(open(STATS))["params"]
    except Exception: return []
    return [p[k] for k in sorted(p) if k.startswith("miner_stats") and isinstance(p[k], dict)]

def _tot(ms):
    hs = ms.get("hs"); un = ms.get("hs_units", "hs")
    try: tot = sum(hs) if isinstance(hs, list) else float(hs or 0)
    except Exception: tot = 0.0
    return tot * {"hs": 1, "khs": 1e3, "mhs": 1e6}.get(un, 1)

def _eh_cpu(ms):
    al = str(ms.get("algo") or "").lower()
    return al.startswith("rx") or al == "xelishashv3"

def hs_atual():
    """estatisticas do minerador de CPU (algo rx/*). Em rigs com GPU+CPU o Hive separa em miner_stats e miner_stats2."""
    bl = _blocos()
    if not bl: return 0.0, 0, 0, 0
    cpu = [b for b in bl if _eh_cpu(b)]
    ms = cpu[0] if cpu else bl[0]
    ar = ms.get("ar") or [0, 0]
    try: return _tot(ms), int(ar[0]), int(ar[1]), int(ms.get("uptime") or 0)
    except Exception: return 0.0, 0, 0, 0

def gpu_hs():
    """hashrate do(s) outro(s) minerador(es) (GPU) quando a rig tem GPU+CPU; None se nao tem"""
    bl = _blocos()
    outros = [b for b in bl if not _eh_cpu(b)]
    if not outros or not any(_eh_cpu(b) for b in bl): return None
    return sum(_tot(b) for b in outros)

def espera_gpu(antes):
    """depois da troca, confere se a GPU voltou (>=70% do que fazia). So avisa; nao desfaz a troca."""
    if not antes: return None
    t0 = time.time(); melhor = 0.0
    while time.time() - t0 < TEMPO_GPU:
        g = gpu_hs() or 0.0
        melhor = max(melhor, g / antes)
        if melhor >= 0.7: break
        time.sleep(ESPERA)
    return melhor

def _conta():
    """usuario (conta Kryptex) e worker, lidos do template do xmrig-new sem imprimir nada"""
    t = open(WALLET).read()
    m = re.search(r'^XMRIG_NEW_TEMPLATE="([^"]*)"', t, re.M)
    if not m or not m.group(1).strip(): raise RuntimeError("template da conta nao encontrado")
    user = m.group(1).split(".")[0]
    import socket
    return user, socket.gethostname()

def _backups(path, ts, manter=5):
    shutil.copy2(path, path + ".sw_bak_" + ts)
    d = os.path.dirname(path) or "."; b = os.path.basename(path) + ".sw_bak_"
    for old in sorted(x for x in os.listdir(d) if x.startswith(b))[:-manter]:
        try: os.remove(os.path.join(d, old))
        except Exception: pass

def _troca_arq(src, dst):
    """os.replace; em pendrive NTFS (fuseblk, ex.: RigXeon2673) o rename por cima falha -> copia o conteudo e confere."""
    try:
        os.replace(src, dst); return
    except OSError:
        pass
    novo = open(src, "rb").read()
    with open(dst, "wb") as f:
        f.write(novo); f.flush(); os.fsync(f.fileno())
    if open(dst, "rb").read() != novo:
        raise RuntimeError("copia do rig.conf nao conferiu")
    try: os.remove(src)
    except OSError: pass

def _grava(path, novo_txt):
    tmp = path + ".sw_tmp"
    with open(tmp, "w") as f: f.write(novo_txt)
    os.chmod(tmp, os.stat(path).st_mode & 0o777)
    # o Hive faz "source" nesses arquivos: se tiver erro de sintaxe, a rig para. Valida antes de trocar.
    if subprocess.run(["bash", "-n", tmp], stdin=subprocess.DEVNULL, capture_output=True).returncode != 0:
        os.remove(tmp); raise RuntimeError("arquivo novo com erro de sintaxe; nao apliquei")
    if novo_txt.count('"') % 2 or novo_txt.count("'") % 2: os.remove(tmp); raise RuntimeError("aspas desbalanceadas")
    return tmp

def mexe_wallet(novo):
    t = open(WALLET).read(); n = t
    pra_srb = bool(COINS[novo].get("srb")); de_srb = _rig_var("MINER") == "srbminer" and bool(re.search(r'^SRBMINER_ALGO="?xelishashv3', t, re.M))   # so desfaz o que ESTE trocador fez (Xelis); o SRBMiner da GPU na Bancada nao e tocado
    rig_novo = None
    bx = bancada_xel(); de_custom = custom_xel_ativo()
    gx = gpu_rig()
    if pra_srb and gx:   # rig com GPU: Xelis no SRBMiner do Hive como MINER2, so CPU
        user, worker = _conta()
        n = re.sub(r'^SRBMINER_[A-Z0-9_]*=.*\n?', '', n, flags=re.M)
        if n and not n.endswith("\n"): n += "\n"
        n += ('SRBMINER_ALGO="xelishashv3"\nSRBMINER_TEMPLATE="%s"\nSRBMINER_WORKER="%s"\nSRBMINER_URL="%s"\n'
              'SRBMINER_PASS="x"\nSRBMINER_TLS=""\nSRBMINER_USER_CONFIG="--disable-gpu"\n') % (user, worker, "\n".join(COINS[novo]["urls"]))
        c1 = 1
        r = open(RIG).read(); rig_novo, k = re.subn(r'^MINER2=.*$', 'MINER2=srbminer', r, count=1, flags=re.M)
        if k != 1: raise RuntimeError("linha MINER2 do rig.conf nao encontrada")
    elif pra_srb and bx:   # Bancada: Xelis pelo SRBMiner custom no lugar do xmrig (MINER2)
        user, worker = _conta()
        n = re.sub(r'^CUSTOM_[A-Z0-9_]*=.*\n?', '', n, flags=re.M)
        if n and not n.endswith("\n"): n += "\n"
        thr = max(1, (os.cpu_count() or 8) - 4)
        n += ('CUSTOM_MINER="srbminer_custom"\nCUSTOM_INSTALL_URL="%s"\nCUSTOM_USER_CONFIG="--algorithm xelishashv3 --disable-gpu --cpu-threads %d --pool %s --wallet %s.%s --password x"\n'
              % (custom_url(), thr, COINS[novo]["url"], user, worker))
        c1 = 1
        r = open(RIG).read(); rig_novo, k = re.subn(r'^MINER2=.*$', 'MINER2=custom', r, count=1, flags=re.M)
        if k != 1: raise RuntimeError("linha MINER2 do rig.conf nao encontrada")
    elif pra_srb:
        user, worker = _conta()
        n = re.sub(r'^SRBMINER_[A-Z0-9_]*=.*\n?', '', n, flags=re.M)
        if n and not n.endswith("\n"): n += "\n"
        n += ('SRBMINER_ALGO="xelishashv3"\nSRBMINER_TEMPLATE="%s"\nSRBMINER_WORKER="%s"\nSRBMINER_URL="%s"\n'
              'SRBMINER_PASS="x"\nSRBMINER_TLS=""\nSRBMINER_USER_CONFIG="--disable-gpu"\n') % (user, worker, "\n".join(COINS[novo]["urls"]))
        c1 = 1
        r = open(RIG).read(); rig_novo, k = re.subn(r'^MINER=.*$', 'MINER=srbminer', r, count=1, flags=re.M)
        if k != 1: raise RuntimeError("linha MINER do rig.conf nao encontrada")
    else:
        n, c1 = re.subn(r'^(XMRIG_NEW_URL=)"[^"]*"', lambda m: m.group(1) + '"' + "\n".join(COINS[novo]["urls"]) + '"', n, count=1, flags=re.M)
        n, c2 = re.subn(r'("xmrig-new":\{"coin":")[A-Z]+(")', r"\g<1>%s\2" % novo.upper(), n)
        if c1 != 1: raise RuntimeError("linha do pool nao encontrada")
        if de_custom:
            n = re.sub(r'^CUSTOM_[A-Z0-9_]*=.*\n?', '', n, flags=re.M)
            r = open(RIG).read(); rig_novo, k = re.subn(r'^MINER2=.*$', 'MINER2=xmrig-new', r, count=1, flags=re.M)
            if k != 1: raise RuntimeError("linha MINER2 do rig.conf nao encontrada")
        if gx and _rig_var("MINER2") == "srbminer":   # volta do Xelis (rig com GPU): MINER2 de volta para xmrig-new
            n = re.sub(r'^SRBMINER_[A-Z0-9_]*=.*\n?', '', n, flags=re.M)
            r = open(RIG).read(); rig_novo, k = re.subn(r'^MINER2=.*$', 'MINER2=xmrig-new', r, count=1, flags=re.M)
            if k != 1: raise RuntimeError("linha MINER2 do rig.conf nao encontrada")
        elif de_srb:
            n = re.sub(r'^SRBMINER_[A-Z0-9_]*=.*\n?', '', n, flags=re.M)
            r = open(RIG).read(); rig_novo, k = re.subn(r'^MINER=.*$', 'MINER=xmrig-new', r, count=1, flags=re.M)
            if k != 1: raise RuntimeError("linha MINER do rig.conf nao encontrada")
    ts = time.strftime("%Y%m%d_%H%M%S")
    tw = _grava(WALLET, n)
    tr = None
    try:
        if rig_novo is not None: tr = _grava(RIG, rig_novo)
    except Exception:
        os.remove(tw); raise
    _backups(WALLET, ts)
    if tr: _backups(RIG, ts, 3); _troca_arq(tr, RIG)
    os.replace(tw, WALLET)
    return ts

def restaura(ts):
    for p in (WALLET, RIG):
        b = p + ".sw_bak_" + ts
        if os.path.exists(b): shutil.copy2(b, p)

T_REST = 0
def reinicia():
    global T_REST
    T_REST = time.time()
    env = dict(os.environ, RIG_CONF=P("RIG_CONF", "/hive-config/rig.conf"), WALLET_CONF=WALLET)
    env["PATH"] = "/hive/bin:/hive/sbin:" + env.get("PATH", "")
    out = open("/tmp/cpu_sw_miner.out", "w")
    r = subprocess.run([MINER, "restart"], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=env, timeout=240)
    out.close()
    return r.returncode

def confirma():
    """hash>0 por 3 leituras seguidas dentro de TEMPO_OK; xmrig precisa ter subido do zero"""
    t0 = time.time(); bons = 0
    while time.time() - t0 < TEMPO_OK:
        time.sleep(ESPERA)
        h, a, r, up = hs_atual()
        novo = up <= (time.time() - T_REST) + 45      # uptime menor que o tempo desde o restart = stats novos
        bons = bons + 1 if (h > 0 and novo) else 0
        if bons >= 3: return True
    return False

def troca(origem, destino, motivo, est):
    log("TROCA %s -> %s (%s)" % (origem, destino, motivo))
    gpu_antes = gpu_hs()
    try: ts = mexe_wallet(destino)
    except Exception as e:
        log("nao troquei: %s" % e); notifica("⚠️ CPU: não consegui preparar a troca para %s (%s). Nada foi mudado." % (COINS[destino]["nome"], e))
        est.setdefault("ruins", {})[destino] = agora() + COINS[destino].get("ruim_h", 6) * 3600; est["ultima_troca"] = agora(); jsave(EST, est); return False
    rc = reinicia()
    ok = rc == 0 and confirma()
    if ok:
        gtxt = ""
        if gpu_antes:
            r = espera_gpu(gpu_antes)
            gtxt = " GPU: %s." % ("voltou a %d%% do que fazia" % round(r * 100) if r and r >= 0.7 else "ainda NÃO voltou ao normal (%d%%), confira" % round((r or 0) * 100))
            log("gpu apos troca: %s" % gtxt)
        est.update(coin=destino, desde=agora(), ultima_troca=agora(), verificar_share_ate=agora() + COINS[destino].get("tempo_share", TEMPO_SHARE), bak=ts, de=origem)
        jsave(EST, est)
        notifica("🔀 CPU: troquei %s → %s (%s). Se não vier share aceito em %d min, volto.%s" % (COINS[origem]["nome"] if origem in COINS else origem, COINS[destino]["nome"], motivo, COINS[destino].get("tempo_share", TEMPO_SHARE) // 60, gtxt))
        return True
    # volta
    log("troca falhou, voltando para %s" % origem)
    restaura(ts); reinicia(); confirma()
    ruins = est.setdefault("ruins", {}); ruins[destino] = agora() + COINS[destino].get("ruim_h", 6) * 3600
    est["ultima_troca"] = agora(); jsave(EST, est)
    notifica("⚠️ CPU: tentei trocar para %s, não subiu direito; voltei para %s. Não tento de novo por 6 h." % (COINS[destino]["nome"], COINS[origem]["nome"] if origem in COINS else origem))
    return False

def verifica_share(est, cfg):
    """apos uma troca, exige share aceito; senao volta para a moeda anterior e marca a nova como ruim"""
    lim = est.get("verificar_share_ate")
    if not lim: return False
    h, a, r, up = hs_atual()
    if a > 0:
        est.pop("verificar_share_ate", None)
        c = est.get("coin")
        if h > 0 and c:
            hs = cfg.setdefault("hs", {}); hs[c] = round(0.7 * hs.get(c, h) + 0.3 * h, 1); jsave(CFG, cfg)
        jsave(EST, est); return False
    if agora() < lim: return False
    de = est.get("de") or cfg.get("casa", "xmr"); cur = est.get("coin")
    log("sem share aceito apos troca para %s; voltando para %s" % (cur, de))
    est.pop("verificar_share_ate", None)
    est.setdefault("ruins", {})[cur] = agora() + COINS.get(cur, {}).get("ruim_h", 6) * 3600
    jsave(EST, est)
    if de in COINS:
        troca(cur, de, "sem share aceito", est)
    return True

def escolhe(atual, sc, livres, cfg):
    """v16 (30/12, pedido do dono): XMR, Tari e Xelis em igualdade. Sem prioridade nem regra especial de saida:
    troca para a que rende mais, so se render margem% a mais que a moeda atual (mesma margem para qualquer par)."""
    m = cfg["margem"]
    if not livres: return atual
    mb = max(livres, key=livres.get)
    if mb != atual and livres[mb] >= sc[atual] * (1 + m): return mb
    return atual

def main():
    cfg = jload(CFG, PADRAO)
    for k, v in PADRAO.items(): cfg.setdefault(k, v)
    cfg["margem"] = MARGEM_MIN
    est = jload(EST, {})
    if cfg.get("desligado"): return 0     # para desligar numa rig: "desligado": true em cpu_sw.json
    if os.path.exists(BENCH): log("teste em andamento, nada a fazer"); return 0
    if gpu_liberada():
        try: garante_pools()
        except Exception as e: log("pools: %r" % (e,))
    if gpu_rig() and (not gpu_liberada() or minha_tag() not in GPU_AUTO): return 0     # v17: rigs com GPU: so testes manuais (--forcar) ate entrarem em GPU_AUTO
    atual = coin_atual()
    if atual is None: log("wallet.conf ilegivel"); return 1
    if atual == "outro": log("flight sheet nao e xmrig-new nas moedas conhecidas; nao mexo"); return 0
    est["coin"] = atual if est.get("coin") != atual else est["coin"]
    h, a, r, up = hs_atual()
    if verifica_share(est, cfg): return 0
    # aprende hashrate da moeda atual quando estavel (>=15 min)
    if h > 0 and up >= 900:
        hs = cfg.setdefault("hs", {}); hs[atual] = round(0.8 * hs.get(atual, h) + 0.2 * h, 1); jsave(CFG, cfg)
    # hashrate RandomX de referencia (XMR e Tari rendem o mesmo); Xelis e estimado por proporcao ate ser medido
    base = cfg["hs"].get(atual) or h
    if not base: log("sem hashrate conhecido"); return 0
    rx = base / ratio_de(atual) if atual in COINS else base
    hs_de = lambda c: cfg["hs"].get(c) or rx * ratio_de(c)
    dados = {}; sc = {}
    ruins = est.get("ruins", {})
    moedas = list(cfg["moedas"])
    if "xel" not in moedas and not cfg.get("sem_xelis"): moedas.append("xel")   # Xelis entra em todas as rigs (so onde for possivel); "sem_xelis": true desliga
    if atual not in moedas: moedas.append(atual)                                 # a moeda atual sempre entra, senao nao sai dela
    for c in moedas:   # a moeda atual sempre entra, senao nao sai dela
        if c not in COINS: continue
        if COINS[c].get("srb") and c != atual and not xel_possivel(): continue
        try:
            dados[c] = wtm(COINS[c]["id"])
            sc[c] = btc_dia(hs_de(c), dados[c], COINS[c]["taxa"])
            if not math.isfinite(sc[c]) or sc[c] <= 0: raise ValueError("score invalido")   # v13: dado podre (infinito/NaN/zero) nao vira decisao
        except Exception as e:
            sc.pop(c, None)
            log("dados de %s indisponiveis (%s)" % (c, type(e).__name__))
    for c in [x for x in sc if x != atual and atual in sc and sc[x] > 5 * sc[atual]]:   # v13: 5x acima da moeda atual = dado suspeito, ignora
        log("dado suspeito de %s (%.1fx a atual); ignorei" % (c, sc[c] / sc[atual])); sc.pop(c)
    if atual not in sc: log("sem dado da moeda atual; nao troco"); return 0
    livres = {c: v for c, v in sc.items() if ruins.get(c, 0) < agora()}
    log("scores(BTC/dia): " + " ".join("%s=%.3e" % (c, v) for c, v in sc.items()) + " atual=%s" % atual)
    est["ultimo_score"] = {c: v for c, v in sc.items()}
    try: scd, _nl = suaviza(est, sc, agora())
    except Exception as e: log("media: %r" % (e,)); scd, _nl = dict(sc), 0
    jsave(EST, est)
    if _nl < MIN_LEITURAS: log("so %d leitura(s) na media; ainda nao decido" % _nl); return 0
    scd = {c: scd.get(c, v) for c, v in sc.items()}
    log("media(BTC/dia, %d leituras): " % _nl + " ".join("%s=%.3e" % (c, v) for c, v in scd.items()))
    melhor = escolhe(atual, scd, livres, cfg)   # v15: 3 verificacoes seguidas (10 min cada) antes de trocar, igual as GPUs
    if melhor == atual:
        if est.get("voto"): est["voto"] = {}; jsave(EST, est)
        return 0
    voto = est.get("voto") or {}
    n = voto.get("n", 0) + 1 if voto.get("cand") == melhor and voto.get("de") == atual else 1
    est["voto"] = {"cand": melhor, "de": atual, "n": n}; jsave(EST, est)
    log("candidata: %s (voto %d/%d)" % (melhor, n, VOTOS))
    if n < VOTOS: return 0
    minimo = MIN_TROCA_MIN if gpu_rig() else MIN_TROCA_CPU_MIN       # v19: 30 min nas rigs com GPU (a conta de custo da parada decide); 1 h nas rigs so de CPU
    if agora() - est.get("ultima_troca", 0) < minimo: log("3 votos ok mas ainda dentro do intervalo minimo entre trocas"); return 0
    _ok, _tx = vale_trocar(minha_tag(), scd, atual, melhor)
    log("custo da troca %s->%s: %s" % (atual, melhor, _tx))
    if not _ok: return 0   # os votos ficam; reavalia na proxima rodada (o preco muda)
    if up and up < 300 and h <= 0: log("minerador ainda carregando; espero"); return 0
    ganho = scd[melhor] / scd[atual] - 1; est['voto'] = {}
    troca(atual, melhor, ("rende ~%d%% a mais" % round(ganho * 100)) if ganho >= 0.02 else "rendimento parecido", est)
    return 0

def trava():
    import fcntl
    f = open(P("SW_LOCK", "/tmp/cpu_sw.lock"), "w")
    try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError: sys.exit(0)
    return f

def forcar(c):
    cfg = jload(CFG, PADRAO); est = jload(EST, {})
    a = coin_atual()
    if c not in COINS or a not in COINS: print("moeda/estado invalido"); return 1
    if COINS[c].get("srb") and not xel_possivel():
        print("esta rig nao faz Xelis (minerador ja usado ou nao e xmrig-new)")
        log("teste recusado: xelis nao possivel (gpu_rig=%s liberada=%s srb manifesto=%s)" % (gpu_rig(), gpu_liberada(), srb_manifesto()))
        notifica("⚠️ Teste de moeda recusado: Xelis ainda não é possível nesta rig (gpu_rig=%s, liberada=%s, SRBMiner no manifesto=%s)." % (gpu_rig(), gpu_liberada(), ".".join(map(str, srb_manifesto()))))
        return 1
    if a == c: print("ja esta em", c); return 0
    ok = troca(a, c, "teste manual", est)
    print("ok" if ok else "falhou e voltou"); return 0 if ok else 2

if __name__ == "__main__":
    _l = trava()
    if len(sys.argv) == 3 and sys.argv[1] == "--forcar":
        sys.exit(forcar(sys.argv[2]))
    if "--versao" in sys.argv: print("cpu_switcher v13"); sys.exit(0)
    try: sys.exit(main())
    except Exception as e:
        log("erro: %r" % (e,)); sys.exit(1)
