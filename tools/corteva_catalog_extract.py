"""Read Corteva source PDF, without mutating production."""
import requests,pymupdf
sources=[
("cpp2025","https://td-agrohim.com/wp-content/uploads/2025/01/corteva_cpp_catalog.pdf",[11,13,15,17,19,21,23,25,27,29,31,33,35,37,39,45,47,51,53,55,57,59,61,63,64,65,67,73,75,77,79,83,85,89,91,95]),
("sat2026","https://www.corteva.com/content/dam/dpagco/corteva/eu/ua/uk/files/catalogues/SAT_catalog.pdf",[3,4,5,6,7,9,10,11])]
for label,url,pages in sources:
 try:
  r=requests.get(url,headers={"User-Agent":"Mozilla/5.0"},timeout=35);print("SOURCE",label,r.status_code,len(r.content),flush=True)
  if not r.ok or not r.content.startswith(b"%PDF"):continue
  d=pymupdf.open(stream=r.content,filetype="pdf");print("PAGECOUNT",len(d),flush=True)
  for pg in pages:
   if pg>=len(d):continue
   t=d[pg].get_text(sort=True)
   print("PAGE",label,pg,repr(t[:800]),flush=True)
 except Exception as e:print("SOURCE_ERROR",label,repr(e),flush=True)
