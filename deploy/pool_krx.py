#!/usr/bin/env python3
# Acompanha o KRX na pool Suprnova (API publica, so leitura) e compara com o que as rigs informam.
# Carteira fica em /home/user/.krx_wallet (chmod 600, nunca impressa). Historico: /home/user/central/krx_pool.jsonl
#   pool_krx.py            coleta (a cada 30 min, pelo timer); avisa queda de rendimento; manda o resumo 1x/dia as 23:05
#   pool_krx.py --texto    imprime o relatorio    pool_krx.py --instala   cria o timer (systemd)
import json, os, statistics, sys, time, urllib.parse, urllib.request
sys.path.insert(0, "/home/user")
KX_F = "/home/user/.kryptex_user"; WORKERS = {"RigCasa3070": "rig1", "RigR9Serie30": "rig2", "RigCasaRx580": "rig3"}
W_F = "/home/user/.krx_wallet"; H_F = "/home/user/central/krx_pool.jsonl"; S_F = "/home/user/krx_pool_estado.json"
BASE = "https://krx.suprnova.cc/api/pools/keryx/"
QUEDA = 0.15   # avisa se KRX por MH/s por dia cai mais de 15% abaixo da mediana dos dias anteriores

def get(tail):
    w = urllib.parse.quote(open(W_F).read().strip(), safe="")
    r = urllib.request.Request(BASE + "miners/" + w + tail, headers={"User-Agent": "rigs-vigia/1"})
    return json.load(urllib.request.urlopen(r, timeout=25))

def iso(s):
    return time.mktime(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone   # UTC -> epoch

def hr(v):
    if isinstance(v, dict): v = v.get("hashrate")
    return float(v or 0)

def coletar():
    m = get(""); p = get("/payments")
    ws = {k: hr(v) for k, v in (m.get("performance", {}).get("workers", {}) or {}).items()}
    amostras = {}
    for s in m.get("performanceSamples", []) or []:
        for k, v in (s.get("workers") or {}).items():
            amostras.setdefault(k, []).append(hr(v))
    media = {k: sum(v) / len(v) for k, v in amostras.items() if v}
    now = time.time()
    cred = [(iso(x["created"]), float(x["amount"]), x.get("status")) for x in p if x.get("type") == "Credit"]
    life = float(m.get("totalBalance", 0))   # total ganho desde sempre (pago + saldo)
    c24 = None
    try:
        for x in reversed(hist()):   # amostra mais recente com 23 h a 30 h de idade
            if 23 * 3600 <= now - x["t"] <= 30 * 3600:
                c24 = (life - x["vida"]) * 86400.0 / (now - x["t"]); break
    except Exception:
        pass
    if c24 is None:
        c24 = float(m.get("todayPaid", 0))   # 1o dia: o que a pool pagou "hoje" (dia UTC, parcial)
    snap = {"t": int(now), "pago": float(m.get("totalPaid", 0)), "saldo": float(m.get("totalBalance", 0)), "naoconf": float(m.get("unconfirmedBalance", 0)),
            "pend": float(m.get("pendingBalance", 0)), "hr": ws, "hr24": media, "c24": c24, "vida": life, "est": "hist" if c24 != float(m.get("todayPaid", 0)) else "hoje",
            "era": m.get("tierEra"), "mix": m.get("modelMix")}
    return snap

def rend(s):   # KRX por MH/s por dia
    mh = sum(s["hr24"].values()) / 1e6
    return s["c24"] / mh if mh > 0 else 0

def texto(s, local=None):
    L = ["\U0001F4CA KRX na pool (Suprnova) \u00b7 \u00faltimas 24 h"]
    mh = sum(s["hr24"].values()) / 1e6
    L.append("Ganho: %.0f KRX/dia (%s)" % (s["c24"], "medido pelas 24 h anteriores" if s.get("est") == "hist" else "pago hoje pela pool, dia UTC at\u00e9 agora; ainda sem 24 h de hist\u00f3rico"))
    L.append("Saldo: %.2f KRX (n\u00e3o confirmado %.2f) \u00b7 j\u00e1 pago no total %.2f" % (s["saldo"], s["naoconf"], s["pago"]))
    for k, v in sorted(s["hr24"].items()):
        part = v / sum(s["hr24"].values()) if sum(s["hr24"].values()) else 0
        L.append("\u2022 %s: pool v\u00ea %.2f MH/s m\u00e9dio (%.0f%%) \u2192 ~%.2f KRX/dia" % (k, v / 1e6, 100 * part, s["c24"] * part))
    L.append("Rendimento: %.1f KRX por MH/s por dia" % rend(s))
    if local:
        for k, v in sorted(local.items()):
            pv = s["hr24"].get(next((w for w, rk in WORKERS.items() if rk == k), k))
            if pv:
                L.append("Confer\u00eancia %s: rig diz %.2f MH/s, pool v\u00ea %.2f MH/s (%+.0f%%)" % (k, v / 1e6, pv / 1e6, 100 * (pv - v) / v if v else 0))
    if s.get("era"):
        L.append("Faixa/\u00e9poca de recompensa por modelo de GPU: %s" % s["era"])
    return "\n".join(L)

def hist():
    try:
        return [json.loads(x) for x in open(H_F) if x.strip()]
    except Exception:
        return []

def local_rigs():   # hashrate medio que a PROPRIA rig informou (historico do bot) nas ultimas 24 h, em H/s, por nome de worker
    out = {}; cnt = {}
    try:
        lim = time.time() - 86400
        for l in open("/home/user/central/hist.jsonl"):
            try: r = json.loads(l)
            except Exception: continue
            if r.get("t", 0) < lim: continue
            for k in ("m1", "m2", "m3"):
                m = r.get(k) or {}
                if str(m.get("algo", "")).lower() == "keryxhash":
                    out[r["rig"]] = out.get(r["rig"], 0) + float(m.get("khs", 0)) * 1000; cnt[r["rig"]] = cnt.get(r["rig"], 0) + 1
    except Exception:
        return {}
    return out, cnt

def local_medio():
    try:
        o, c = local_rigs()
    except Exception:
        return {}
    return {k: o[k] / c[k] for k in o if c.get(k)}

def local_algo(algo, horas=24):
    """hashrate medio (H/s) que cada rig informou para um algoritmo nas ultimas horas"""
    o = {}; c = {}
    try:
        lim = time.time() - horas * 3600
        for l in open("/home/user/central/hist.jsonl"):
            try: r = json.loads(l)
            except Exception: continue
            if r.get("t", 0) < lim: continue
            for k in ("m1", "m2", "m3"):
                m = r.get(k) or {}
                if str(m.get("algo", "")).lower() == algo and float(m.get("khs", 0)) > 0:
                    o[r["rig"]] = o.get(r["rig"], 0) + float(m["khs"]) * 1000; c[r["rig"]] = c.get(r["rig"], 0) + 1
    except Exception:
        return {}
    return {k: o[k] / c[k] for k in o}

def kx_get(coin):
    import gzip
    u = open(KX_F).read().strip()
    r = urllib.request.Request("https://pool.kryptex.com/%s/api/v3/miner/workers/%s" % (coin, u), headers={"Accept-Encoding": "gzip", "User-Agent": "rigs-vigia/1"})
    b = urllib.request.urlopen(r, timeout=25).read()
    try: b = gzip.decompress(b)
    except Exception: pass
    return json.loads(b).get("results", [])

def kx_texto():
    L = ["\U0001F4CA Kryptex (pool) x o que as rigs informam \u00b7 24 h"]
    for coin, algo, nome in (("prl", "pearlhash", "PRL"), ("xmr", "rx/0", "XMR")):
        try: ws = kx_get(coin)
        except Exception as e:
            L.append("%s: sem leitura (%s)" % (nome, type(e).__name__)); continue
        loc = local_algo(algo)
        for w in sorted(ws, key=lambda x: x.get("worker", "")):
            if w.get("status") != "online" and not w.get("avg_hashrate_24h"): continue
            pv = float(w.get("avg_hashrate_24h") or 0); rk = WORKERS.get(w.get("worker")); lv = loc.get(rk) if rk else None
            conf = (" \u00b7 rig diz %s (%+.0f%%)" % (_u(lv), 100 * (pv - lv) / lv if lv else 0)) if lv else ""
            L.append("%s %s: pool v\u00ea %s \u00b7 %d v\u00e1lidos, %d stale, %d inv\u00e1lidos \u00b7 %s%s" % (nome, w.get("worker"), _u(pv), w.get("valid", 0), w.get("stale", 0), w.get("invalid", 0), w.get("status"), conf))
    return "\n".join(L)

def _u(h):
    for lim, un in ((1e12, "TH/s"), (1e9, "GH/s"), (1e6, "MH/s"), (1e3, "kH/s")):
        if h >= lim: return "%.2f %s" % (h / lim, un)
    return "%.0f H/s" % h

def enviar(t):
    try:
        import notifica; notifica.enviar(t)
    except Exception as e:
        print("sem envio:", type(e).__name__)

def main(a):
    if "--instala" in a:
        d = "/etc/systemd/system/"
        open(d + "pool-krx.service", "w").write("[Unit]\nDescription=KRX pool tracker\n[Service]\nType=oneshot\nExecStart=/usr/bin/python3 /home/user/pool_krx.py\n")
        open(d + "pool-krx.timer", "w").write("[Unit]\nDescription=KRX pool tracker\n[Timer]\nOnCalendar=*:0/30\nPersistent=true\n[Install]\nWantedBy=timers.target\n")
        os.system("systemctl daemon-reload && systemctl enable --now pool-krx.timer"); print("timer ok"); return 0
    s = coletar()
    if "--kx" in a:
        print(kx_texto()); return 0
    if "--texto" in a:
        print(texto(s, None)); return 0
    os.makedirs(os.path.dirname(H_F), exist_ok=True)
    open(H_F, "a").write(json.dumps(s) + "\n")
    try: est = json.load(open(S_F))
    except Exception: est = {}
    lt = time.localtime(time.time() - 3 * 3600)   # America/Sao_Paulo
    dia = time.strftime("%Y-%m-%d", lt)
    h = hist()
    # queda de rendimento: compara o rendimento de agora com a mediana das amostras de 1 a 7 dias atras (1 por dia)
    ant = [rend(x) for x in h if 86400 < s["t"] - x["t"] <= 7 * 86400 and x["t"] % 48 < 1 or False]
    ant = [rend(x) for i, x in enumerate(h) if 86400 < s["t"] - x["t"] <= 7 * 86400][::48]
    ant = [v for v in ant if v > 0]
    if len(ant) >= 3 and rend(s) > 0:
        med = statistics.median(ant)
        if rend(s) < med * (1 - QUEDA) and time.time() - est.get("av_queda", 0) > 6 * 3600:
            est["av_queda"] = time.time()
            enviar("\u26a0\ufe0f KRX: o rendimento por MH/s ca\u00edu %.0f%% (agora %.3f, normal ~%.3f KRX por MH/s por dia). Pode ser mudan\u00e7a na recompensa/dificuldade da pool ou rejeitos. Veja /pool." % (100 * (1 - rend(s) / med), rend(s), med))
    # mudanca da faixa/epoca de recompensa por modelo de GPU (tierEra): avisa na hora (a 1a leitura so memoriza)
    era = json.dumps(s.get("era"), sort_keys=True) if s.get("era") is not None else None
    if era is not None:
        if est.get("era") is not None and est["era"] != era:
            enviar("\U0001F514 KRX: a faixa/\u00e9poca de recompensa da pool mudou.\nAntes: %s\nAgora: %s\nIsso pode alterar quanto cada modelo de GPU rende; fico de olho no rendimento (veja /pool)." % (est["era"][:200], era[:200]))
        est["era"] = era
    if (lt.tm_hour, lt.tm_min) >= (23, 5) and est.get("dia") != dia:
        est["dia"] = dia
        enviar(texto(s, local_medio()))
        try: enviar(kx_texto())
        except Exception: pass
    json.dump(est, open(S_F, "w"))
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
