"""One short-lived process per untrusted file; stdout is a bounded JSON result."""
import sys, json, re, heapq, io, base64


def select_passages(parts, question):
    terms=set(re.findall(r"\w{2,}",question.lower())[:64])
    best=[];index=0
    for part in parts:
        for start in range(0,len(part),1800):
            text=part[start:start+2200]
            if not text.strip(): continue
            lower=text.lower();score=sum(term in lower for term in terms)
            item=(score,-index,text)
            if len(best)<8: heapq.heappush(best,item)
            elif item[:2]>best[0][:2]: heapq.heapreplace(best,item)
            index+=1
    return [{"index":-i,"text":t} for _,i,t in sorted(best,reverse=True)]


def parse(path,kind,question):
    if kind.startswith("image/"):
        from PIL import Image, ImageOps
        import warnings
        Image.MAX_IMAGE_PIXELS=40_000_000
        warnings.simplefilter("error",Image.DecompressionBombWarning)
        with Image.open(path) as im:
            if im.width*im.height>40_000_000: raise ValueError("Image too large")
            if im.format not in ("PNG","JPEG","WEBP"): raise ValueError("Invalid image format")
            im=ImageOps.exif_transpose(im).convert("RGB");im.thumbnail((1568,1568))
            out=io.BytesIO();im.save(out,format="JPEG",quality=80)
        return {"image":base64.b64encode(out.getvalue()).decode()}
    if kind=="application/pdf":
        from pypdf import PdfReader
        with open(path,"rb") as f:
            if f.read(5)!=b"%PDF-": raise ValueError("Invalid PDF")
            f.seek(0);reader=PdfReader(f)
            if reader.is_encrypted or len(reader.pages)>500: raise ValueError("Unsupported PDF")
            def pages():
                total=0
                for n,page in enumerate(reader.pages):
                    text=page.extract_text() or "";total+=len(text)
                    if total>10_000_000: raise ValueError("PDF too complex")
                    yield f"Page {n+1}\n"+text if text.strip() else ""
            return {"passages":select_passages(pages(),question)}
    with open(path,encoding="utf-8-sig",errors="strict") as f:
        def blocks():
            overlap=""
            while True:
                text=f.read(65536)
                if not text: break
                if "\0" in text: raise ValueError("Binary data")
                yield overlap+text;overlap=text[-400:]
        return {"passages":select_passages(blocks(),question)}


if __name__=="__main__":
    try:
        if sys.platform=="linux":
            import resource
            resource.setrlimit(resource.RLIMIT_AS,(768*1024*1024,768*1024*1024))
            resource.setrlimit(resource.RLIMIT_CPU,(30,30))
        request=json.loads(sys.stdin.read(16000))
        print(json.dumps(parse(sys.argv[1],sys.argv[2],request["question"])))
    except Exception:
        sys.exit(1)
