import json,sys
def sh(o,p='',dep=0):
    if isinstance(o,dict):
        for k,v in list(o.items())[:40]:
            if isinstance(v,(dict,list)):
                print(p+k,type(v).__name__,len(v))
                if dep<3: sh(v,p+'  ',dep+1)
            else: print(p+k,'=',str(v)[:28])
    elif isinstance(o,list) and o: sh(o[0],p+'[0] ',dep+1)
d=json.load(open('/tmp/km.json')); sh(d)
p=json.load(open('/tmp/kp.json')); print(len(p), sorted(set(x['type'] for x in p)), sorted(p[0].keys()))
