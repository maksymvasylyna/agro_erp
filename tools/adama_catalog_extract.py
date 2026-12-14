"""One-time analysis of official ADAMA Ukraine 2026 PDF; no DB writes."""
import fitz
import requests
URL = "https://www.adama.com/ukraine/sites/adama_ukraine/files/documents/2026-02/ADAMA_CATALOG_2026.pdf"
res=requests.get(URL,timeout=90);res.raise_for_status()
print("PDF_BYTES",len(res.content),flush=True)
doc=fitz.open(stream=res.content,filetype="pdf")
print("PDF_PAGES",len(doc),flush=True)
for k in [3,4,5,6,7,12,22,34,45,52,60,70]:
 if k>=len(doc):continue
 s=doc[k].get_text(sort=True)
 print("ADAMA_SAMPLE_PAGE",k,repr(s[:2800]),flush=True)
