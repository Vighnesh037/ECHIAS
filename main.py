
from fastapi import FastAPI

app = FastAPI(
    title="ECHIAS",
    description="Emergency Healthcare Information Access System",
    version="0.1.0",
)

@app.get("/")
def home():
    return {"message": "ECHIAS API is running"}

@app.get("/health")
def health():
    return {"status": "healthy"}
