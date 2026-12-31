import os, shutil, urllib.request
UP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")

def upload(path):
    if os.getenv("CLOUDINARY_URL", "").strip():
        import cloudinary.uploader
        return cloudinary.uploader.upload(path, folder="fixproof")["secure_url"]
    name = "local_" + os.path.basename(path)   # no Cloudinary: keep photo on this computer
    os.makedirs(UP, exist_ok=True)
    shutil.copyfile(path, os.path.join(UP, name))
    return "/uploads/" + name

def download(url, path):
    if url.startswith("/uploads/"):
        shutil.copyfile(os.path.join(UP, os.path.basename(url)), path)
    else:
        urllib.request.urlretrieve(url, path)
