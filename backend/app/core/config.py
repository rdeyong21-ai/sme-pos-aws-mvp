import os
import boto3
from dotenv import load_dotenv

load_dotenv()

def _load_ssm_parameters(region: str, prefix: str = "/sme-inventory/") -> dict:
    ssm = boto3.client("ssm", region_name=region)
    params = {}
    paginator = ssm.get_paginator("get_parameters_by_path")
    for page in paginator.paginate(Path=prefix, WithDecryption=True):
        for item in page.get("Parameters", []):
            key = item["Name"].removeprefix(prefix).upper()
            params[key] = item["Value"]
    return params

class Settings:
    def init(self):
        self.APP_ENV = os.getenv("APP_ENV", "local")
        self.AWS_REGION = os.getenv("AWS_REGION", "eu-west-1")
        self.USE_SSM = os.getenv("USE_SSM", "false").lower() == "true"

        ssm_values = _load_ssm_parameters(self.AWS_REGION) if self.USE_SSM else {}

        self.DATABASE_URL = ssm_values.get("DATABASE_URL") or os.getenv("DATABASE_URL", "")
        self.JWT_SECRET_KEY = ssm_values.get("JWT_SECRET_KEY") or os.getenv("JWT_SECRET_KEY", "dev-secret-change-me")
        self.JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
        self.ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))
        self.SNS_TOPIC_ARN = ssm_values.get("SNS_TOPIC_ARN") or os.getenv("SNS_TOPIC_ARN", "")

settings = Settings()
