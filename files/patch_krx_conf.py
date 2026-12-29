#!/usr/bin/env python3
# patch_krx_conf.py - Rig 1: compara o que o trocador estima de KRX com o rendimento real medido pela pool.
# 1) switcher_krx_prl.py grava krx_est.json (moedas/dia estimadas, MH/s, preco usado) ao calcular o KRX
# 2) pool_krx.py mostra a comparacao no relatorio diario da pool
# Troca por texto exato, com backup, py_compile e volta atras se algo falhar. Nao mexe em minerador.
import os, shutil, py_compile, sys
H = "/home/user/"
SW, PK = H + "switcher_krx_prl.py", H + "pool_krx.py"

SW_A = '        usd = moedas_dia * c["btc"] * btcusd\n'
SW_B = SW_A + ('        try:\n'
               '            if nome == "KRX":\n'
               '                import json as _j, time as _t\n'
               '                _j.dump({"coins_dia": moedas_dia, "mhs": m["hr"] / 1e6, "preco_usd": c["btc"] * btcusd, "t": _t.time()}, open(H_EST, "w"))\n'
               '        except Exception:\n'
               '            pass\n')
SW_HDR_A = "def calcular():\n"
SW_HDR_B = 'H_EST = "/home/user/krx_est.json"\n\n\n' + SW_HDR_A

PK_A = '    L.append("Rendimento: %.1f KRX por MH/s por dia" % rend(s))\n'
PK_B = PK_A + ('    try:\n'
               '        import json as _j, time as _t\n'
               '        _e = _j.load(open("/home/user/krx_est.json"))\n'
               '        if _e.get("mhs") and _t.time() - _e.get("t", 0) < 7200 and rend(s):\n'
               '            _ey = _e["coins_dia"] / _e["mhs"]\n'
               '            L.append("Trocador estima %.0f KRX por MH/s por dia (pre\\u00e7o usado US$ %.6f) \\u2192 real \\u00e9 %.0f%% disso" % (_ey, _e["preco_usd"], 100 * rend(s) / _ey))\n'
               '    except Exception:\n'
               '        pass\n')

def aplicar(path, trocas):
    s = open(path).read()
    for a, b in trocas:
        if s.count(a) != 1:
            print("trecho nao encontrado uma vez so em", path); return False
        s = s.replace(a, b)
    shutil.copy2(path, path + ".bak_krxconf")
    open(path, "w").write(s)
    try:
        py_compile.compile(path, doraise=True)
    except Exception as e:
        shutil.copy2(path + ".bak_krxconf", path); print("nao compila, desfeito:", path, type(e).__name__); return False
    return True

if __name__ == "__main__":
    ok1 = aplicar(SW, [(SW_A, SW_B), (SW_HDR_A, SW_HDR_B)])
    ok2 = aplicar(PK, [(PK_A, PK_B)]) if ok1 else False
    if ok1 and not ok2:
        shutil.copy2(SW + ".bak_krxconf", SW); print("desfeito o switcher")
    print("OK" if ok1 and ok2 else "FALHOU")
    sys.exit(0 if ok1 and ok2 else 1)
