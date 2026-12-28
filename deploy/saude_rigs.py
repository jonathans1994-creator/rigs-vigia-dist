# -*- coding: utf-8 -*-
"""Saude das rigs: resumos nos horarios fixos + vigia de problemas (so le dados, nao executa nada nas rigs)."""
import os, json, time, datetime as dt, html
HORAS = [(7, 0), (10, 0), (12, 0), (16, 0), (21, 0), (23, 0)]
ARQ = os.environ.get("SAUDE_ESTADO", "/home/user/saude_estado.json")
T_VIGIA = int(os.environ.get("SAUDE_T1", "600"))      # 10 min: comeco a acompanhar
T_ATENCAO = int(os.environ.get("SAUDE_T2", "1800"))   # 30 min: preciso de voce
T_OK = int(os.environ.get("SAUDE_TOK", "90"))         # sumiu por 90 s = resolvido
JANELA = 5400                                          # nao envia resumo atrasado > 90 min

def _ler():
    try:
        return json.load(open(ARQ))
    except Exception:
        return {}

def _gravar(d):
    tmp = ARQ + ".tmp"
    json.dump(d, open(tmp, "w"))
    os.replace(tmp, ARQ)

def problemas(ctx, agora):
    """lista de (chave, nome, tipo, texto)"""
    out = []
    ul, rigs, stale = ctx["ultimo"], ctx["RIGS"], ctx["STALE"]
    for r in rigs:
        nome = rigs[r][0]
        s = ul.get(r)
        if not s:
            continue
        idade = agora - (s.get("rx", s.get("t", 0)))
        if idade > stale:
            out.append((r, nome, "offline", "sem dados h\u00e1 %s" % ctx["dur"](idade)))
            continue
        m1 = s.get("m1")
        if not (m1 and m1.get("khs", 0) > 0):
            if s.get("manut"):
                continue
            out.append((r, nome, "parado", "minerador parado"))
            continue
        try:
            mt = ctx["maxtemp"](s)
        except Exception:
            mt = 0
        if mt >= 85:
            out.append((r, nome, "temp", "temperatura alta (%d \u00b0C)" % mt))
        tot = m1.get("ac", 0) + m1.get("rj", 0)
        if tot >= 150 and 100.0 * m1.get("rj", 0) / tot > 4:
            out.append((r, nome, "rejeitos", "muitos rejeitados (%.1f%%)" % (100.0 * m1["rj"] / tot)))
    try:
        d = ctx["cpu_ler"]()
    except Exception:
        d = {}
    for k in d:
        if k.startswith("_"):
            continue
        st = d[k]
        nome = str(st.get("nome", k))
        key = "cpu:" + k
        idade = agora - st.get("rx", 0)
        if idade > 1200:
            out.append((key, nome, "offline", "sem sinal h\u00e1 %s" % ctx["dur"](idade)))
            continue
        if (st.get("tot") or 0) <= 100:
            out.append((key, nome, "parado", "minerador parado"))
            continue
        if (st.get("temp") or 0) >= 90:
            out.append((key, nome, "temp", "CPU quente (%d \u00b0C)" % st["temp"]))
        a, rj = st.get("acc", 0), st.get("rej", 0)
        if a + rj >= 150 and 100.0 * rj / (a + rj) > 4:
            out.append((key, nome, "rejeitos", "muitos rejeitados (%.1f%%)" % (100.0 * rj / (a + rj))))
    return out

def veredito(ctx, agora, est):
    pr = problemas(ctx, agora)
    if not pr:
        return "\u2705 <b>Tudo rodando normal.</b> Nenhuma rig com problema."
    ls = []
    precisa = False
    for key, nome, tipo, txt in pr:
        p = est.get("p", {}).get(key + "|" + tipo)
        if p and agora - p["ini"] >= T_ATENCAO:
            precisa = True
            ls.append("\u2022 \U0001F6A8 %s: %s (h\u00e1 %s) \u2014 precisa de voc\u00ea" % (html.escape(nome), txt, ctx["dur"](agora - p["ini"])))
        elif p and agora - p["ini"] >= T_VIGIA:
            ls.append("\u2022 \U0001F440 %s: %s (h\u00e1 %s) \u2014 estou acompanhando" % (html.escape(nome), txt, ctx["dur"](agora - p["ini"])))
        else:
            ls.append("\u2022 \u26a0\ufe0f %s: %s (agora h\u00e1 pouco) \u2014 reavalio em alguns minutos" % (html.escape(nome), txt))
    cab = "\U0001F6A8 <b>Precisa de aten\u00e7\u00e3o sua:</b>" if precisa else "\U0001F440 <b>Em acompanhamento:</b>"
    return cab + "\n" + "\n".join(ls)

def resumo(ctx, titulo, agora=None):
    agora = agora or time.time()
    est = _ler()
    return "\U0001F4CA <b>%s</b>\n\n%s\n\n%s" % (titulo, ctx["status"](), veredito(ctx, agora, est))


NOMES = {"keryxhash": "KRX", "pearlhash": "PRL", "rx/0": "XMR", "quantus": "QUAN", "xelishashv3": "XEL", "tari": "XTM"}

def _hs(khs):
    k = float(khs or 0)
    if k >= 1e9: return ("%.2f TH/s" % (k / 1e9)).replace(".", ",")
    if k >= 1e6: return ("%.2f GH/s" % (k / 1e6)).replace(".", ",")
    if k >= 1e3: return ("%.2f MH/s" % (k / 1e3)).replace(".", ",")
    return ("%.2f kH/s" % k).replace(".", ",")

# quais placas fazem cada moeda (rotulo no /tempo)
GPUS = {"rig1": {"keryxhash": "3\u00d73070", "pearlhash": "3\u00d73070", "rx/0": "CPU"},
        "rig2": {"keryxhash": "3060 Ti + 3070 Laptop", "pearlhash": "3060 Laptop", "rx/0": "CPU"},
        "rig3": {"quantus": "RX 580", "rx/0": "CPU"}}

def tempo_texto(ctx, dias=1, agora=None):
    """horas, hashrate medio e shares aceitos por moeda de cada rig (le o historico do bot)"""
    import collections as C
    agora = agora or time.time()
    tz = ctx.get("tz")
    hoje = dt.datetime.fromtimestamp(agora, tz).replace(hour=0, minute=0, second=0, microsecond=0)
    d0 = (hoje - dt.timedelta(days=dias - 1)).timestamp()
    S = C.defaultdict(list)
    try:
        for l in open(ctx["hist"]):
            try:
                s = json.loads(l)
            except Exception:
                continue
            if s.get("rig") and s.get("t", 0) >= d0:
                S[s["rig"]].append(s)
    except Exception:
        return "Sem hist\u00f3rico dispon\u00edvel."
    out = ["\u23f1 <b>Tempo por moeda</b> (%s)" % ("hoje" if dias == 1 else "\u00faltimos %d dias" % dias)]
    for r in ctx["RIGS"]:
        L = sorted(S.get(r, []), key=lambda x: x["t"])
        if len(L) < 2:
            continue
        T = C.defaultdict(float); H = C.defaultdict(float); A = C.defaultdict(int); cob = 0.0
        for a, b in zip(L, L[1:]):
            raw = b["t"] - a["t"]; g = min(raw, 900)
            if raw <= 900: cob += raw
            for k in ("m1", "m2", "m3"):
                m = a.get(k); n = b.get(k)
                if m and m.get("khs", 0) > 0:
                    al = str(m.get("algo")).lower()
                    T[al] += g; H[al] += g * float(m["khs"])
                    if n and str(n.get("algo")).lower() == al and raw <= 900:
                        d = n.get("ac", 0) - m.get("ac", 0)
                        A[al] += d if d >= 0 else n.get("ac", 0)
            if not (a.get("m1") and a["m1"].get("khs", 0) > 0):
                T["parado"] += g
        total = L[-1]["t"] - L[0]["t"]
        ini = dt.datetime.fromtimestamp(L[0]["t"], tz).strftime("%d/%m %H:%M")
        out.append("<b>%s</b> \u2014 desde %s, dados em %d%% do per\u00edodo" % (html.escape(ctx["RIGS"][r][0]), ini, round(100.0 * cob / total) if total else 0))
        for k, v in sorted(T.items(), key=lambda kv: -kv[1]):
            if k == "parado":
                out.append("  \u2022 parado %.1fh" % (v / 3600.0)); continue
            gp = GPUS.get(r, {}).get(k)
            out.append("  \u2022 %s%s %.1fh \u00b7 m\u00e9dia %s \u00b7 %d shares" % (NOMES.get(k, k), (" (%s)" % gp) if gp else "", v / 3600.0, _hs(H[k] / v if v else 0), A[k]))
    out.append("\nHoras e shares v\u00eam das amostras do bot (~3 min). Lacunas maiores que 15 min n\u00e3o entram.")
    return "\n".join(out)

def tick(ctx, agora=None, tz=None):
    agora = agora or time.time()
    est = _ler()
    est.setdefault("p", {}); est.setdefault("env", {})
    n = dt.datetime.fromtimestamp(agora, tz) if tz else dt.datetime.fromtimestamp(agora)
    # 1) resumos nos horarios fixos
    for h, m in HORAS:
        slot = n.replace(hour=h, minute=m, second=0, microsecond=0)
        chave = n.strftime("%Y-%m-%d") + " %02d:%02d" % (h, m)
        if n >= slot and (n - slot).total_seconds() <= JANELA and chave not in est["env"]:
            est["env"] = {k: v for k, v in est["env"].items() if k.startswith(n.strftime("%Y-%m-%d"))}
            est["env"][chave] = 1
            _gravar(est)
            ctx["tg"](resumo(ctx, "Resumo das rigs \u00b7 %02d:%02d" % (h, m), agora))
            if (h, m) == (23, 0):
                ctx["tg"](tempo_texto(ctx, 1, agora))
            est = _ler(); est.setdefault("p", {}); est.setdefault("env", {})
    # 2) vigia de problemas
    pr = problemas(ctx, agora)
    ativos = set()
    for key, nome, tipo, txt in pr:
        k = key + "|" + tipo
        ativos.add(k)
        p = est["p"].get(k)
        if not p:
            p = est["p"][k] = {"ini": agora, "visto": agora, "est": 0, "nome": nome, "tipo": tipo}
        p["visto"] = agora
        dur = agora - p["ini"]
        if dur >= T_ATENCAO and p["est"] < 2:
            p["est"] = 2
            ctx["tg"]("\U0001F6A8 <b>%s</b> continua com problema: %s, h\u00e1 %s. Essa precisa de voc\u00ea \u2014 n\u00e3o resolveu sozinha. Vou lembrar no pr\u00f3ximo resumo." % (html.escape(nome), txt, ctx["dur"](dur)))
        elif dur >= T_VIGIA and p["est"] < 1 and tipo != "offline":
            p["est"] = 1
            ctx["tg"]("\U0001F440 <b>%s</b>: %s h\u00e1 %s. Estou acompanhando; se n\u00e3o voltar ao normal em ~%d min, aviso que precisa de voc\u00ea." % (html.escape(nome), txt, ctx["dur"](dur), (T_ATENCAO - dur) // 60 + 1))
    for k in list(est["p"]):
        if k in ativos:
            continue
        p = est["p"][k]
        if agora - p.get("visto", 0) >= T_OK:
            if p["est"] >= 1:
                ctx["tg"]("\u2705 <b>%s</b> voltou ao normal (%s) ap\u00f3s %s." % (html.escape(p.get("nome", k)), p.get("tipo", ""), ctx["dur"](agora - p["ini"])))
            del est["p"][k]
    _gravar(est)
