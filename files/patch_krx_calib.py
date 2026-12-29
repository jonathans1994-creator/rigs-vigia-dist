#!/usr/bin/env python3
# patch_krx_calib.py - Rig 1: calibrador diario do KRX.
#  - hoje (29/12): fator de ajuste do KRX no switcher = 0.47 (meio termo entre o 0.70 antigo e ~0.24 medido)
#  - a partir de 30/12: o relatorio diario da pool (pool_krx.py) mede o rendimento real, calcula o fator e grava krx_calib.json;
#    o switcher passa a usar esse fator (100%). Fator = media dos ultimos 3 dias medidos (1o dia = o proprio valor), limitado a 0.10-1.00.
# Troca por texto exato, com backup, py_compile e volta atras se algo falhar. Nao mexe em minerador.
import os, shutil, py_compile, sys
H = "/home/user/"
SW, PK = H + "switcher_krx_prl.py", H + "pool_krx.py"

SW_TROCAS = [
 ('AJUSTE = {"PRL": 0.96, "KRX": 0.70}', 'AJUSTE = {"PRL": 0.96, "KRX": 0.47}'),
 ('* AJUSTE[nome]\n', '* _ajuste(nome)\n'),
 ('{"coins_dia": moedas_dia, "mhs":', '{"coins_dia": moedas_dia, "ajuste": _ajuste(nome), "mhs":'),
 ('def calcular():\n',
  'def _ajuste(nome):\n'
  '    """fator de ajuste da moeda; o do KRX vem do calibrador diario (krx_calib.json) quando valido e recente"""\n'
  '    if nome == "KRX":\n'
  '        try:\n'
  '            j = json.load(open("/home/user/krx_calib.json"))\n'
  '            f = float(j["fator"])\n'
  '            if 0.10 <= f <= 1.0 and time.time() - float(j["t"]) < 3 * 86400:\n'
  '                return f\n'
  '        except Exception:\n'
  '            pass\n'
  '    return AJUSTE[nome]\n\n\n'
  'def calcular():\n'),
]

PK_A = '    L.append("Rendimento: %.1f KRX por MH/s por dia" % rend(s))\n'
PK_B = PK_A + ('    try:\n'
               '        _c = calibrar(s)\n'
               '        if _c:\n'
               '            L.append(_c)\n'
               '    except Exception:\n'
               '        pass\n')
PK_FUNC_A = 'def texto(s, local=None):\n'
PK_FUNC_B = '''CALIB_F = "/home/user/krx_calib.json"
CALIB_DESDE = 1798599600   # 30/12/2026 00:00 (-03): so calibra a partir de amanha


def calibrar(s):
    """1x por dia, com 24 h completas da pool: fator = fator usado * (real / estimado). Usa a media dos ultimos 3 dias."""
    import json as _j, time as _t
    agora = _t.time()
    if agora < CALIB_DESDE or s.get("est") != "hist":
        return None
    dia = _t.strftime("%Y-%m-%d")
    try:
        cal = _j.load(open(CALIB_F))
    except Exception:
        cal = {}
    if cal.get("dia") == dia:
        return None
    e = _j.load(open("/home/user/krx_est.json"))
    real = rend(s)
    if not (real > 0 and e.get("mhs") and agora - e.get("t", 0) < 7200):
        return None
    usado = float(e.get("ajuste") or 0.47)
    novo = max(0.10, min(1.0, usado * real / (e["coins_dia"] / e["mhs"])))
    hist = (cal.get("hist") or [])[-2:] + [round(novo, 4)]
    fator = round(max(0.10, min(1.0, sum(hist) / len(hist))), 4)
    antes = cal.get("fator", usado)
    _j.dump({"fator": fator, "medido": round(novo, 4), "hist": hist, "dia": dia, "t": agora}, open(CALIB_F, "w"))
    return "Calibrador KRX: fator %.2f \\u2192 %.2f (hoje medi %.2f; m\\u00e9dia dos \\u00faltimos %d dias)" % (antes, fator, novo, len(hist))


''' + PK_FUNC_A

def aplicar(path, trocas):
    s = open(path).read()
    for a, b in trocas:
        if s.count(a) != 1:
            print("trecho nao encontrado uma vez so em", os.path.basename(path), ":", a[:40].strip()); return False
        s = s.replace(a, b)
    shutil.copy2(path, path + ".bak_calib")
    open(path, "w").write(s)
    try:
        py_compile.compile(path, doraise=True)
    except Exception as e:
        shutil.copy2(path + ".bak_calib", path); print("nao compila, desfeito:", os.path.basename(path), type(e).__name__); return False
    return True

if __name__ == "__main__":
    ok1 = aplicar(SW, SW_TROCAS)
    ok2 = aplicar(PK, [(PK_FUNC_A, PK_FUNC_B), (PK_A, PK_B)]) if ok1 else False
    if ok1 and not ok2:
        shutil.copy2(SW + ".bak_calib", SW); print("desfeito o switcher")
    print("OK" if ok1 and ok2 else "FALHOU")
    sys.exit(0 if ok1 and ok2 else 1)
