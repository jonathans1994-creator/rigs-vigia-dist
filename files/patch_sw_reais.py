#!/usr/bin/env python3
"""Patch: o trocador KRX/PRL passa a usar hashrate e watts REAIS medidos pelo vigia
(vigia_wd.json), em vez de numeros fixos. Se a medida nao for confiavel, usa os fixos.
Aborta sem mexer se a ancora nao for encontrada exatamente uma vez."""
import sys, shutil, py_compile, os
ALVO = sys.argv[1] if len(sys.argv) > 1 else "/home/user/switcher_krx_prl.py"
ANCORA = "def calcular():\n    d = dados_wtm()\n"
NOVO = '''def _aplicar_reais():
    """Usa hashrate/watts reais do vigia_wd.json (base) quando confiaveis (reais_v1)."""
    try:
        arq = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vigia_wd.json")
        base = json.load(open(arq)).get("base", {})
    except Exception:
        return
    agora = time.time()
    for nome, m in MOEDAS.items():
        try:
            m.setdefault("_hr0", m["hr"])
            m.setdefault("_w0", m["w"])
            r = base.get(nome) or {}
            hr = float(r["khs"]) * 1000.0
            w = float(r["w"])
            ok = (r.get("n", 0) >= 20 and r.get("gpus") == GPUS
                  and agora - float(r.get("atualizado", 0)) < 7 * 86400
                  and 0.7 <= hr / m["_hr0"] <= 1.3 and 0.7 <= w / m["_w0"] <= 1.3)
        except Exception:
            ok = False
        if ok:
            novo_hr, novo_w = hr, w
        else:
            novo_hr, novo_w = m.get("_hr0", m["hr"]), m.get("_w0", m["w"])
        if (novo_hr, novo_w) != (m["hr"], m["w"]):
            logging.info("%s: usando %s (hash %.4g H/s, %.0f W)", nome,
                         "medida real" if ok else "valor fixo", novo_hr, novo_w)
        m["hr"], m["w"] = novo_hr, novo_w


def calcular():
    d = dados_wtm()
    _aplicar_reais()
'''
src = open(ALVO, encoding="utf-8").read()
if "_aplicar_reais" in src:
    print("ja aplicado"); sys.exit(0)
if src.count(ANCORA) != 1:
    print("ABORTA: ancora nao unica/ausente:", src.count(ANCORA)); sys.exit(2)
shutil.copy(ALVO, ALVO + ".bak_reais")
open(ALVO, "w", encoding="utf-8").write(src.replace(ANCORA, NOVO))
try:
    py_compile.compile(ALVO, doraise=True)
except Exception as e:
    shutil.copy(ALVO + ".bak_reais", ALVO); print("ERRO compilar, revertido:", e); sys.exit(3)
print("OK aplicado")
