#!/usr/bin/env python3
# patch_cotacao_reserva.py - Rigs 1 e 2 (switcher_krx_prl.py): cotacao de reserva do dolar e do bitcoin.
# Problema (log real da Rig 1): a API de cotacao (awesomeapi) deu timeout ~105 vezes; sem valor de reserva a rodada inteira era
# abortada ("EXCECAO") e perdia o voto da troca. Agora: se a API falhar, usa o ultimo valor bom com ate 6 h; acima disso mantem o erro
# (continua nao trocando). USD/BRL e BTC-USD valem igual para as duas moedas, entao um valor de algumas horas nao muda a escolha.
# Troca por texto exato, com backup, py_compile e volta atras se algo falhar. Nao mexe em minerador nem reinicia nada.
import os, shutil, py_compile, sys
SW = "/home/user/switcher_krx_prl.py"
A1 = '    brl = float(http("GET", "https://economia.awesomeapi.com.br/json/last/USD-BRL")["USDBRL"]["bid"])\n'
A2 = '    btcusd = float(http("GET", "https://economia.awesomeapi.com.br/json/last/BTC-USD")["BTCUSD"]["bid"])\n'
B1 = '    brl = _cotacao("brl", lambda: float(http("GET", "https://economia.awesomeapi.com.br/json/last/USD-BRL")["USDBRL"]["bid"]))\n'
B2 = '    btcusd = _cotacao("btcusd", lambda: float(http("GET", "https://economia.awesomeapi.com.br/json/last/BTC-USD")["BTCUSD"]["bid"]))\n'
FUNC = '''def _cotacao(nome, busca, validade=6 * 3600):
    """valor ao vivo; se a API falhar, usa o ultimo valor bom (ate 6 h). Acima disso, repete o erro (a rodada nao troca)."""
    import json as _j, time as _t
    arq = "/home/user/cotacao_cache.json"
    try:
        v = busca()
        if not (v > 0 and v < float("inf")):
            raise ValueError("cotacao invalida")
        try:
            c = _j.load(open(arq))
        except Exception:
            c = {}
        c[nome] = [v, _t.time()]
        _j.dump(c, open(arq + ".tmp", "w")); os.replace(arq + ".tmp", arq)
        return v
    except Exception as e:
        try:
            v, t = _j.load(open(arq))[nome]
            if 0 < _t.time() - t <= validade and v > 0:
                logging.warning("Cotacao %s indisponivel (%s); uso o valor de %d min atras", nome, type(e).__name__, (_t.time() - t) / 60)
                return float(v)
        except Exception:
            pass
        raise


def calcular():
'''
def main():
    s = open(SW).read()
    if "_cotacao(" in s:
        print("ja aplicado"); return 0
    for a in (A1, A2, "def calcular():\n"):
        if s.count(a) != 1:
            print("trecho nao encontrado uma vez so:", a[:50].strip()); return 1
    if "import os" not in s.split("def ")[0] and "\nimport os" not in s and ", os" not in s.split("def ")[0]:
        print("sem import os no topo; nao aplico"); return 1
    novo = s.replace(A1, B1).replace(A2, B2).replace("def calcular():\n", FUNC, 1)
    shutil.copy2(SW, SW + ".bak_cot")
    open(SW, "w").write(novo)
    try:
        py_compile.compile(SW, doraise=True)
    except Exception as e:
        shutil.copy2(SW + ".bak_cot", SW); print("erro de sintaxe; voltei ao original:", type(e).__name__); return 1
    print("ok (backup .bak_cot). Falta reiniciar o switcher para valer: systemctl restart switcher-krx-prl")
    return 0
if __name__ == "__main__":
    sys.exit(main())
