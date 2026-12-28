import json, sys, collections as C, datetime as D
z = D.timezone(D.timedelta(hours=-3))
d0 = D.datetime.fromisoformat(sys.argv[1] if len(sys.argv) > 1 else "2026-12-25").replace(tzinfo=z).timestamp()
S = C.defaultdict(list)
for l in open("/home/user/central/hist.jsonl"):
    try: s = json.loads(l)
    except Exception: continue
    if s.get("rig") and s.get("t", 0) >= d0: S[s["rig"]].append(s)
for r in sorted(S):
    L = sorted(S[r], key=lambda x: x["t"]); T = C.defaultdict(float)
    print(r, "amostras:", len(L), "desde", D.datetime.fromtimestamp(L[0]["t"], z).strftime("%d/%m %H:%M"))
    for a, b in zip(L, L[1:]):
        g = min(b["t"] - a["t"], 900); dia = D.datetime.fromtimestamp(a["t"], z).strftime("%d/%m")
        for k in ("m1", "m2"):
            m = a.get(k)
            if m and m.get("khs", 0) > 0: T[(dia, k, str(m.get("algo")))] += g
        if not (a.get("m1") and a["m1"].get("khs", 0) > 0): T[(dia, "m1", "PARADO")] += g
    for k in sorted(T): print(" ", k[0], k[1], k[2], "%.1fh" % (T[k] / 3600))
