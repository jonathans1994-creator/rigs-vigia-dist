import json, re, sys, urllib.request, gzip
t = open("/hive-config/wallet.conf").read()
m = re.search(r'^XMRIG_NEW_TEMPLATE="([^"]*)"', t, re.M)
user = m.group(1).split(".")[0]
open("/home/user/.kryptex_user", "w").write(user); import os; os.chmod("/home/user/.kryptex_user", 0o600)
def get(coin, tail):
    r = urllib.request.Request("https://pool.kryptex.com/%s/api/%s/%s" % (coin, tail, user), headers={"Accept-Encoding": "gzip", "User-Agent": "rigs-vigia/1"})
    b = urllib.request.urlopen(r, timeout=25).read()
    try: b = gzip.decompress(b)
    except Exception: pass
    return json.loads(b)
def sh(o, p="", d=0):
    if isinstance(o, dict):
        for k, v in list(o.items())[:25]:
            if isinstance(v, (dict, list)): print(p + k, type(v).__name__, len(v)); d < 2 and sh(v, p + "  ", d + 1)
            else: print(p + k, "=", str(v)[:24])
    elif isinstance(o, list) and o: sh(o[0], p + "[0] ", d + 1)
for coin in ("prl", "xmr"):
    for tail in ("v1/miner/balance", "v3/miner/workers"):
        try: print("==", coin, tail); sh(get(coin, tail))
        except Exception as e: print("erro", coin, tail, type(e).__name__, str(e)[:60].replace(user, "<u>"))
