"""Source text extraction proxy probe. Does not modify Anna."""
import requests
from urllib.parse import quote
source="https://www.adama.com/ukraine/sites/adama_ukraine/files/documents/2026-02/ADAMA_CATALOG_2026.pdf"
urls=[
"https://r.jina.ai/"+source,
"https://r.jina.ai/https://www.adama.com/ukraine/ua/media/6666/download?attachment=",
"https://www.adama.com/ukraine/ua/media/6666/download?attachment=",
"https://www.adama.com/ukraine/sites/adama_ukraine/files/documents/2026-02/ADAMA_CATALOG_2026.pdf?source=web"
]
for u in urls:
 try:
  r=requests.get(u,timeout=30,headers={"User-Agent":"Googlebot","Accept":"text/plain,application/pdf,*/*"})
  print("SOURCE",r.status_code,len(r.content),r.headers.get("Content-Type"),u,flush=True)
  if r.ok:
   print("SAMPLE",repr(r.text[:1100]),flush=True)
 except Exception as e:print("ERROR",type(e).__name__,str(e)[:150],flush=True)
