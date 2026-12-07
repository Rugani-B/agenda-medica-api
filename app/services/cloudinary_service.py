import os
import cloudinary
import cloudinary.uploader
from dotenv import load_dotenv

load_dotenv()

cloudinary.config(
    cloud_name=os.getenv("CLOUDINARY_CLOUD_NAME"),
    api_key=os.getenv("CLOUDINARY_API_KEY"),
    api_secret=os.getenv("CLOUDINARY_API_SECRET"),
    secure=True,
)


def upload_anexo(caminho_local: str, paciente_id: int, nome_arquivo: str) -> str:
    """
    Faz upload do arquivo para o Cloudinary.
    Retorna a URL pública segura (https).
    PDFs são enviados como resource_type='raw'.
    """
    ext = os.path.splitext(nome_arquivo)[1].lower()
    resource_type = "raw" if ext == ".pdf" else "image"

    public_id = f"agenda_medica/paciente_{paciente_id}/{nome_arquivo}"

    result = cloudinary.uploader.upload(
        caminho_local,
        public_id=public_id,
        resource_type=resource_type,
        type="upload",
        access_mode="public",
        overwrite=True,
        use_filename=True,
        unique_filename=False,
    )
    return result["secure_url"]


def deletar_anexo(url: str) -> None:
    """Remove o arquivo do Cloudinary a partir da URL."""
    try:
        # Extrai o public_id da URL
        parte = url.split("/upload/")[-1]
        # Remove versão (v12345/) se presente
        if parte.startswith("v") and "/" in parte:
            parte = parte.split("/", 1)[1]
        public_id = parte.rsplit(".", 1)[0]  # remove extensão
        cloudinary.uploader.destroy(public_id, resource_type="raw")
        cloudinary.uploader.destroy(public_id, resource_type="image")
    except Exception:
        pass


def url_download(caminho: str) -> str:
    """Link assinado para abrir um arquivo do Cloudinary (outras URLs voltam iguais)."""
    import re
    from urllib.parse import unquote
    import cloudinary.utils
    m = re.search(r'/(?:raw|image)/upload/(?:v\d+/)?(.+)', caminho or "")
    if not m or "cloudinary.com" not in caminho:
        return caminho
    public_id = unquote(m.group(1))
    fmt = public_id.rsplit('.', 1)[-1].lower() if '.' in public_id else ''
    if fmt == "pdf":
        return cloudinary.utils.private_download_url(public_id, "", resource_type="raw", type="upload")
    return cloudinary.utils.private_download_url(public_id.rsplit('.', 1)[0], fmt,
                                                 resource_type="image", type="upload")
