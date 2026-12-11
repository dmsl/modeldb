from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import llm_parser

ROOT = Path(__file__).resolve().parent / "assets"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/assets", StaticFiles(directory=ROOT), name="assets")

@app.get("/")
@app.get("/variants")
def view():
    return FileResponse(ROOT / "pi/index.html")

class RequestText(BaseModel):
    text: str = Field(min_length=1, max_length=600)

@app.post("/pi/parse")
def parse(query: RequestText):
    return llm_parser.parse(query.text)
