import io
import pytest
from test_security import client, schema, signup, login
from app import attachments
from app.db import Attachment, SessionLocal
from app.attachment_parser import parse


class Store:
    def __init__(self): self.objects={}
    def generate_presigned_url(self, operation, Params, ExpiresIn):
        self.params=Params
        return "https://example.invalid/upload"
    def head_object(self, Bucket, Key):
        return {"ContentLength":len(self.objects.get(Key,b""))}
    def get_object(self, Bucket, Key): return {"Body":io.BytesIO(self.objects[Key])}
    def delete_object(self, Bucket, Key): self.objects.pop(Key,None)


@pytest.fixture
def storage(monkeypatch):
    store=Store();monkeypatch.setattr(attachments,"storage",lambda public=False:store)
    return store


def create(client,storage,data=b"The launch code is cobalt. "*20):
    r=client.post("/api/attachments/init",json={"name":"notes.txt","size":len(data)})
    assert r.status_code==200,r.text
    id=r.json()["id"]
    with SessionLocal() as db: key=db.get(Attachment,id).storage_key
    storage.objects[key]=data
    return id,key


def test_size_boundary_and_immutable_upload(client,storage):
    signup(client);login(client)
    r=client.post("/api/attachments/init",json={"name":"large.txt","size":50_000_000})
    assert r.status_code==200
    assert storage.params["ContentLength"]==50_000_000
    assert storage.params["IfNoneMatch"]=="*"
    for size in (0,50_000_001):
        assert client.post("/api/attachments/init",json={"name":"large.txt","size":size}).status_code==422
    assert client.post("/api/attachments/init",json={"name":"evil.html","size":10}).status_code==400


def test_attachment_auth_size_mismatch_and_tombstone(client,storage):
    assert client.post("/api/attachments/init",json={"name":"a.txt","size":10}).status_code==401
    signup(client);login(client);id,key=create(client,storage)
    original=storage.objects[key];storage.objects[key]=b"wrong size"
    assert client.post(f"/api/attachments/{id}/complete").status_code==413
    storage.objects[key]=original
    assert client.post(f"/api/attachments/{id}/complete").status_code==200
    assert client.delete(f"/api/attachments/{id}").status_code==200
    storage.objects[key]=original  # replaying a previously signed PUT cannot restore access
    assert client.post(f"/api/attachments/{id}/complete").status_code==404


def test_owner_isolation_and_grounded_query(client,storage,monkeypatch):
    signup(client);login(client);id,key=create(client,storage)
    assert client.post(f"/api/attachments/{id}/query",json={"question":"Launch code?"}).status_code==409
    client.post(f"/api/attachments/{id}/complete")
    def answer(question,sources):
        assert sources and "cobalt" in sources[0]["text"]
        return "The launch code is cobalt [1]."
    monkeypatch.setattr(attachments,"generate",answer)
    r=client.post(f"/api/attachments/{id}/query",json={"question":"What is the launch code?"})
    assert r.status_code==200,r.text
    assert r.json()["sources"][0]["document_id"]==id
    client.post("/api/auth/logout")
    signup(client,"second@example.com");login(client,"second@example.com")
    assert client.post(f"/api/attachments/{id}/complete").status_code==404
    assert client.post(f"/api/attachments/{id}/query",json={"question":"Launch code?"}).status_code==404
    assert client.delete(f"/api/attachments/{id}").status_code==404


def test_50mb_text_retrieves_tail_without_truncation(tmp_path):
    p=tmp_path/"large.txt";tail=b" The secret launch identifier is ultramarine-739."
    with p.open("wb") as f:
        f.write(b" "*(50_000_000-len(tail)));f.write(tail)
    r=parse(str(p),"text/plain","ultramarine launch identifier")
    assert any("ultramarine-739" in x["text"] for x in r["passages"])


def test_image_and_invalid_file_parser(tmp_path):
    from PIL import Image
    p=tmp_path/"picture.png";Image.new("RGB",(20,20),"red").save(p)
    assert parse(str(p),"image/png","What colour?")["image"]
    p.write_bytes(b"not a PDF")
    with pytest.raises(ValueError): parse(str(p),"application/pdf","What?")
