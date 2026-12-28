#!/usr/bin/env python3
# Registro de precos do PRL (so na Rig 1, onde existe central_bot.py): 1 linha por hora em /home/user/prl_precos.csv
# colunas: data_hora, prl_usd, prl_btc, btc_usdt. Fonte publica (CoinGecko = media das corretoras; Binance para BTC).
# So le precos publicos; nao usa carteira, usuario de pool nem qualquer segredo. Nao mexe em minerador.
import json, os, sys, time, urllib.request
CSV = os.environ.get("PRL_CSV", "/home/user/prl_precos.csv")
INTERVALO = 3600
MAX_LINHAS = 4000

def _get(url):
    r = urllib.request.Request(url, headers={"User-Agent": "rigs-registro/1"})
    return json.load(urllib.request.urlopen(r, timeout=15))

def passo(agora=None):
    agora = agora or time.time()
    try:
        if agora - os.path.getmtime(CSV) < INTERVALO:
            return
    except OSError:
        pass
    try:
        g = _get("https://api.coingecko.com/api/v3/simple/price?ids=pearl-2&vs_currencies=usd,btc")["pearl-2"]
        b = float(_get("https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT")["price"])
        linha = "%s,%.5f,%.9f,%.2f\n" % (time.strftime("%Y-%m-%d %H:%M", time.localtime(agora)), float(g["usd"]), float(g["btc"]), b)
    except Exception:
        # tenta de novo em ~10 min (nao grava linha ruim); "toca" o arquivo so se ele existir
        try:
            os.utime(CSV, (agora - INTERVALO + 600, agora - INTERVALO + 600))
        except OSError:
            pass
        return
    novo = not os.path.exists(CSV)
    with open(CSV, "a") as f:
        if novo:
            f.write("data_hora,prl_usd,prl_btc,btc_usdt\n")
        f.write(linha)
    try:
        L = open(CSV).read().splitlines()
        if len(L) > MAX_LINHAS:
            open(CSV, "w").write("\n".join([L[0]] + L[-(MAX_LINHAS - 1):]) + "\n")
    except Exception:
        pass

if __name__ == "__main__":
    passo()
