#!/usr/bin/env python3
# cpu_switcher.py v1 - troca a moeda da CPU (XMR / Tari) pela que rende mais, com margem e trava de tempo.
# Nao imprime nem guarda carteira/usuario. So muda a linha do pool (XMRIG_NEW_URL) e o rotulo META do wallet.conf.
import json, os, re, sys, time, shutil, subprocess, urllib.request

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
}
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

def coin_atual():
    try: t = open(WALLET).read()
    except Exception: return None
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
    return str(ms.get("algo") or "").lower().startswith("rx")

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

def mexe_wallet(novo):
    t = open(WALLET).read()
    n = t
    n, c1 = re.subn(r'^(XMRIG_NEW_URL=)"[^"]*"', lambda m: m.group(1) + '"' + "\n".join(COINS[novo]["urls"]) + '"', n, count=1, flags=re.M)
    n, c2 = re.subn(r'("xmrig-new":\{"coin":")[A-Z]+(")', r"\g<1>%s\2" % novo.upper(), n)
    if c1 != 1: raise RuntimeError("linha do pool nao encontrada")
    ts = time.strftime("%Y%m%d_%H%M%S")
    shutil.copy2(WALLET, WALLET + ".sw_bak_" + ts)
    baks = sorted(x for x in os.listdir(os.path.dirname(WALLET) or ".") if x.startswith(os.path.basename(WALLET) + ".sw_bak_"))
    for old in baks[:-5]:
        try: os.remove(os.path.join(os.path.dirname(WALLET), old))
        except Exception: pass
    tmp = WALLET + ".sw_tmp"
    with open(tmp, "w") as f: f.write(n)
    os.chmod(tmp, os.stat(WALLET).st_mode & 0o777)
    # o Hive faz "source" nesse arquivo: se tiver erro de sintaxe, a rig para. Valida antes de trocar.
    if subprocess.run(["bash", "-n", tmp], stdin=subprocess.DEVNULL, capture_output=True).returncode != 0:
        os.remove(tmp); raise RuntimeError("wallet.conf novo com erro de sintaxe; nao apliquei")
    if n.count('"') % 2 or n.count("'") % 2: os.remove(tmp); raise RuntimeError("aspas desbalanceadas")
    os.replace(tmp, WALLET)
    return ts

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
        est.setdefault("ruins", {})[destino] = agora() + 6 * 3600; est["ultima_troca"] = agora(); jsave(EST, est); return False
    rc = reinicia()
    ok = rc == 0 and confirma()
    if ok:
        gtxt = ""
        if gpu_antes:
            r = espera_gpu(gpu_antes)
            gtxt = " GPU: %s." % ("voltou a %d%% do que fazia" % round(r * 100) if r and r >= 0.7 else "ainda NÃO voltou ao normal (%d%%), confira" % round((r or 0) * 100))
            log("gpu apos troca: %s" % gtxt)
        est.update(coin=destino, desde=agora(), ultima_troca=agora(), verificar_share_ate=agora() + TEMPO_SHARE, bak=ts, de=origem)
        jsave(EST, est)
        notifica("🔀 CPU: troquei %s → %s (%s). Se não vier share aceito em 25 min, volto.%s" % (COINS[origem]["nome"] if origem in COINS else origem, COINS[destino]["nome"], motivo, gtxt))
        return True
    # volta
    log("troca falhou, voltando para %s" % origem)
    bakf = WALLET + ".sw_bak_" + ts
    if os.path.exists(bakf):
        shutil.copy2(bakf, WALLET); reinicia(); confirma()
    ruins = est.setdefault("ruins", {}); ruins[destino] = agora() + 6 * 3600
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
    est.setdefault("ruins", {})[cur] = agora() + 6 * 3600
    jsave(EST, est)
    if de in COINS:
        troca(cur, de, "sem share aceito", est)
    return True

def escolhe(atual, sc, livres, cfg):
    """Prioridade (pedido do dono): XMR e Tari primeiro, Xelis por ultimo.
    - entre XMR e Tari: so troca se a outra rende margem% a mais que a atual
    - de XMR/Tari para Xelis: Xelis precisa render margem% a mais que a MELHOR de XMR/Tari
    - saindo do Xelis: volta para XMR/Tari se a melhor delas render pelo menos (1-saida)% do Xelis (diferenca pequena ja basta)"""
    m = cfg["margem"]; saida = cfg.get("saida_xelis", 0.10)
    prio = lambda c: COINS[c]["prio"] if c in COINS else 9
    p1 = {c: v for c, v in livres.items() if prio(c) == 1}
    p2 = {c: v for c, v in livres.items() if prio(c) > 1}
    mb = max(p1, key=p1.get) if p1 else None
    if prio(atual) > 1:                      # esta no Xelis (ou similar)
        if mb and p1[mb] >= sc[atual] * (1 - saida): return mb
        return atual
    # esta em XMR/Tari
    if mb and mb != atual and p1[mb] >= sc[atual] * (1 + m): return mb
    if p2:
        xb = max(p2, key=p2.get)
        base = max(sc[atual], p1[mb]) if mb else sc[atual]
        if p2[xb] >= base * (1 + m): return xb
    return atual

def main():
    cfg = jload(CFG, PADRAO)
    for k, v in PADRAO.items(): cfg.setdefault(k, v)
    est = jload(EST, {})
    if cfg.get("desligado"): return 0     # para desligar numa rig: "desligado": true em cpu_sw.json
    if os.path.exists(BENCH): log("teste em andamento, nada a fazer"); return 0
    atual = coin_atual()
    if atual is None: log("wallet.conf ilegivel"); return 1
    if atual == "outro": log("flight sheet nao e xmrig-new nas moedas conhecidas; nao mexo"); return 0
    est["coin"] = atual if est.get("coin") != atual else est["coin"]
    h, a, r, up = hs_atual()
    if verifica_share(est, cfg): return 0
    # aprende hashrate da moeda atual quando estavel (>=15 min)
    if h > 0 and up >= 900:
        hs = cfg.setdefault("hs", {}); hs[atual] = round(0.8 * hs.get(atual, h) + 0.2 * h, 1); jsave(CFG, cfg)
    # RandomX: mesmo hashrate para XMR e Tari
    base = cfg["hs"].get(atual) or h
    if not base: log("sem hashrate conhecido"); return 0
    dados = {}; sc = {}
    ruins = est.get("ruins", {})
    for c in cfg["moedas"]:
        if c not in COINS: continue
        try:
            dados[c] = wtm(COINS[c]["id"])
            sc[c] = btc_dia(cfg["hs"].get(c, base), dados[c], COINS[c]["taxa"])
        except Exception as e:
            log("dados de %s indisponiveis (%s)" % (c, type(e).__name__))
    if atual not in sc: log("sem dado da moeda atual; nao troco"); return 0
    livres = {c: v for c, v in sc.items() if ruins.get(c, 0) < agora()}
    log("scores(BTC/dia): " + " ".join("%s=%.3e" % (c, v) for c, v in sc.items()) + " atual=%s" % atual)
    est["ultimo_score"] = {c: v for c, v in sc.items()}; jsave(EST, est)
    melhor = escolhe(atual, sc, livres, cfg)
    if melhor == atual: return 0
    log("candidata: %s" % melhor)
    minimo = cfg.get("min_troca_gpu_s", 10800) if gpu_hs() is not None else cfg["min_troca_s"]
    if agora() - est.get("ultima_troca", 0) < minimo: log("margem ok mas ainda dentro do intervalo minimo entre trocas"); return 0
    if up and up < 300 and h <= 0: log("minerador ainda carregando; espero"); return 0
    ganho = sc[melhor] / sc[atual] - 1
    troca(atual, melhor, ("rende ~%d%% a mais" % round(ganho * 100)) if ganho > 0 else "diferença pequena, prefiro a de prioridade maior", est)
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
    if a == c: print("ja esta em", c); return 0
    ok = troca(a, c, "teste manual", est)
    print("ok" if ok else "falhou e voltou"); return 0 if ok else 2

if __name__ == "__main__":
    _l = trava()
    if len(sys.argv) == 3 and sys.argv[1] == "--forcar":
        sys.exit(forcar(sys.argv[2]))
    if "--versao" in sys.argv: print("cpu_switcher v6"); sys.exit(0)
    try: sys.exit(main())
    except Exception as e:
        log("erro: %r" % (e,)); sys.exit(1)
