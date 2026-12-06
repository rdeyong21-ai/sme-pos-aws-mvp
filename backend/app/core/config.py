import os
from pathlib import Path
from dotenv import load_dotenv

try:
    import boto3
except ImportError:
    boto3 = None

for candidate in (Path(".env"), Path("../.env")):
    if candidate.exists():
        load_dotenv(dotenv_path=candidate, override=False)
        break


def _load_ssm_parameters(region: str, prefix: str = "/sme-inventory/") -> dict:
    if boto3 is None:
        raise RuntimeError("boto3 is not installed. Install boto3 to load parameters from AWS SSM.")
    ssm = boto3.client("ssm", region_name=region)
    params = {}
    paginator = ssm.get_paginator("get_parameters_by_path")
    for page in paginator.paginate(Path=prefix, WithDecryption=True):
        for item in page.get("Parameters", []):
            key = item["Name"].removeprefix(prefix).upper()
            params[key] = item["Value"]
    return params


class Settings:
    def __init__(self):
        self.APP_ENV = os.getenv("APP_ENV", "local")
        self.AWS_REGION = os.getenv("AWS_REGION", "eu-west-1")
        self.USE_SSM = os.getenv("USE_SSM", "false").lower() == "true"
        ssm_params = _load_ssm_parameters(self.AWS_REGION) if self.USE_SSM else {}
        self.DATABASE_URL = (
            ssm_params.get("DATABASE_URL")
            or os.getenv("DATABASE_URL")
            or "postgresql+asyncpg://postgres:postgres@localhost:5432/sme_inventory"
        )
        self.JWT_SECRET_KEY = (
            ssm_params.get("JWT_SECRET_KEY")
            or os.getenv("JWT_SECRET_KEY")
            or "local-dev-secret-change-for-aws-ssm"
        )
        self.JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
        self.ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))
        self.SNS_TOPIC_ARN = ssm_params.get("SNS_TOPIC_ARN") or os.getenv("SNS_TOPIC_ARN", "")


settings = Settings()