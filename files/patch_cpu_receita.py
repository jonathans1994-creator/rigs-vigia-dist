#!/usr/bin/env python3
"""Patch do central_bot.py: receita bruta estimada das rigs de CPU + total geral.
Uso: patch_cpu_receita.py ARQUIVO   (faz copia .bak_cpurec, aplica, confere sintaxe)
Sem segredos. Aborta sem mexer se algum ponto de encaixe nao for encontrado."""
import py_compile, shutil, sys

arq = sys.argv[1]
s = open(arq, encoding="utf-8").read()
if "def bloco_cpu_rec(" in s:
    print("ja aplicado"); sys.exit(0)

def troca(s, a, b):
    if s.count(a) != 1:
        sys.exit("ponto de encaixe nao encontrado/unico: %r" % a[:60])
    return s.replace(a, b, 1)

# 1) guarda a receita (BTC/dia * tempo) por dia, enquanto a rig minera
A1 = '        h.append([agora, float(st.get("tot") or 0)])\n'
B1 = '''        try:
            _bd = float(st.get("btc_dia") or 0); _tt = float(st.get("tot") or 0)
            if _bd > 0 and _tt > 100 and h:
                _dt = min(agora - h[-1][0], 900)
                if _dt > 0:
                    _dia = dia_str(dt.datetime.fromtimestamp(agora, TZ))
                    _r = d.setdefault("_rec", {}).setdefault(k, {})
                    _r[_dia] = _r.get(_dia, 0.0) + _bd * _dt / 86400.0
                    for _o in sorted(_r)[:-45]: _r.pop(_o, None)
        except Exception:
            pass
''' + A1
s = troca(s, A1, B1)

# 2) funcoes novas, antes do montar
A2 = 'def montar(titulo, ms, refs, rot, nota=""):\n'
B2 = '''_PER = None
_BRL = {"t": 0, "v": 0.0}
def _btcbrl():
    try:
        if _BRL["v"] and time.time() - _BRL["t"] < 3600: return _BRL["v"]
        import urllib.request as _u
        j = json.loads(_u.urlopen("https://api.binance.com/api/v3/ticker/price?symbol=BTCBRL", timeout=10).read())
        _BRL["v"] = float(j["price"]); _BRL["t"] = time.time()
    except Exception:
        pass
    return _BRL["v"]
def cpu_rec_periodo(i0, i1):
    d = cpu_ler(); rec = d.get("_rec") or {}
    a = dia_str(dt.datetime.fromtimestamp(i0, TZ)); b = dia_str(dt.datetime.fromtimestamp(max(i0, i1 - 1), TZ))
    out = []
    for k in sorted(x for x in d if not x.startswith("_")):
        btc = sum(v for dia, v in (rec.get(k) or {}).items() if a <= dia <= b)
        out.append((str(d[k].get("nome") or k), btc))
    return out
def bloco_cpu_rec(per):
    if not per: return None, None
    try:
        r = cpu_rec_periodo(*per)
    except Exception:
        return None, None
    if not r: return None, None
    brl = _btcbrl()
    if not brl: return None, None
    ls = ["\\U0001F5A5 <b>Rigs de CPU</b> \\u00b7 receita bruta estimada (sem energia)"]
    tot = 0.0
    for nome, btc in r:
        v = btc * brl; tot += v
        ls.append("  %s: R$ %s" % (html.escape(nome), virg("%.2f" % v)))
    ls.append("  <b>Total das CPUs: R$ %s</b>" % virg("%.2f" % tot))
    return "\\n".join(ls), tot
''' + A2
s = troca(s, A2, B2)

# 3) mostra o bloco e o total geral no fim do montar
A3 = '    _c = bloco_cpu_dia()\n    return _r + ("\\n\\n" + _c if _c else "")\n'
B3 = '''    _c = bloco_cpu_dia()
    try:
        _blk, _tc = bloco_cpu_rec(_PER)
        if _blk:
            _r += "\\n\\n" + _blk
            _t = somar(ms.values())
            if _t and _t.get("rec") is not None:
                _cu = sum(((ms.get(x) or {}).get("kwh", 0)) * TARIFA[x] for x in RIGS)
                _ger = _t["rec"] + _tc
                _r += ("\\n\\n\\U0001F4B0 <b>Total geral</b> (estimado): R$ %s\\n  GPUs R$ %s + CPUs R$ %s\\n"
                       "  Saldo depois da energia das 3 rigs de GPU: R$ %s (CPUs sem energia)") % (
                    virg("%.2f" % _ger), virg("%.2f" % _t["rec"]), virg("%.2f" % _tc), virg("%+.2f" % (_ger - _cu)))
    except Exception:
        pass
''' + '    return _r + ("\\n\\n" + _c if _c else "")\n'
s = troca(s, A3, B3)

# 4) guarda o periodo do relatorio
A4 = 'def resumo(ini, fim, titulo):\n'
s = troca(s, A4, A4 + '    global _PER; _PER = (ini, fim)\n')
A5 = 'def resumo_periodo(titulo, d0, d1, p0, p1, rot):\n'
s = troca(s, A5, A5 + '    global _PER; _PER = (int(d0.timestamp()), int((d1 + dt.timedelta(days=1)).timestamp()))\n')

shutil.copy2(arq, arq + ".bak_cpurec")
open(arq, "w", encoding="utf-8").write(s)
py_compile.compile(arq, doraise=True)
print("ok")
