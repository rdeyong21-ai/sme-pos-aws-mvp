from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db

app = FastAPI(
    title="SME Cloud Inventory & Sales Tracker API",
    version="1.0.0",
    description="Multi-tenant POS & Inventory backend deployed on AWS (EC2/ECR, RDS, SSM, SNS)",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Restrict to CloudFront domain once Member A deploys
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/health", tags=["Monitoring"])
async def health_check(db: AsyncSession = Depends(get_db)):
    try:
        await db.execute(text("SELECT 1"))
        return {"status": "healthy", "database": "connected"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database unreachable: {exc}")
