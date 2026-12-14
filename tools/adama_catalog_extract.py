"""Official ADAMA 2026 source PDF preflight and extraction probe; never writes to DB."""
import pymupdf
import requests
URLS = [
"https://www.adama.com/ukraine/ua/media/6666/download?attachment=",
"https://www.adama.com/ukraine/ua/media/6666/download",
"https://www.adama.com/ukraine/sites/adama_ukraine/files/documents/2025-09/ADAMA_2026.pdf",
"https://www.adama.com/ukraine/sites/adama_ukraine/files/documents/2025-12/ADAMA_CATALOG_2026-N.pdf",
"https://www.adama.com/ukraine/sites/adama_ukraine/files/documents/2026-02/ADAMA_CATALOG_2026.pdf",
]
headers={"User-Agent":"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36","Accept":"application/pdf,*/*"}
doc=None
for url in URLS:
 try:
  r=requests.get(url,timeout=25,headers=headers)
  print("PDF_SOURCE",r.status_code,len(r.content),r.headers.get("Content-Type"),url,flush=True)
  if r.status_code==200 and r.content.startswith(b"%PDF"):
   doc=pymupdf.open(stream=r.content,filetype="pdf");break
 except Exception as e:print("PDF_ERROR",str(e)[:240],flush=True)
if doc is None: raise RuntimeError("No source PDF publicly available to CI runner")
print("PDF_PAGES",len(doc),flush=True)
for k in [3,4,5,6,7,12,22,34,45,52,60,70]:
 if k>=len(doc):continue
 s=doc[k].get_text(sort=True)
 print("ADAMA_SAMPLE_PAGE",k,repr(s[:2600]),flush=True)
