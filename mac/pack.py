import hashlib,os,sys,zipfile
src,out,n=sys.argv[1:4]; os.makedirs(out,exist_ok=True); f=f"{out}/app-{n}.zip"
with zipfile.ZipFile(f,"w",zipfile.ZIP_DEFLATED) as z:
    for d,ds,fs in os.walk(src):
        ds[:]=[x for x in ds if x!="__pycache__"]
        for x in fs: z.write(os.path.join(d,x),os.path.relpath(os.path.join(d,x),src))
open(out+"/latest.txt","w").write(f"{n} {hashlib.sha256(open(f,'rb').read()).hexdigest()}\n")
