import os
from typing import Any

import pandas as pd
import requests
import streamlit as st


def _settings():
    try:
        base_url = st.secrets["API_BASE_URL"]
        api_token = st.secrets["API_TOKEN"]
    except Exception:
        base_url = os.getenv("API_BASE_URL", "")
        api_token = os.getenv("API_TOKEN", "")

    base_url = str(base_url).strip().rstrip("/")
    api_token = str(api_token).strip()
    if not base_url or not api_token:
        raise RuntimeError(
            "API_BASE_URL or API_TOKEN is missing. Configure both in Streamlit Cloud Secrets."
        )
    return base_url, api_token


def _post(path: str, payload: dict[str, Any] | None = None):
    base_url, api_token = _settings()
    try:
        response = requests.post(
            f"{base_url}{path}",
            json=payload or {},
            headers={"X-API-Key": api_token},
            timeout=90,
        )
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", "API request failed")
            except Exception:
                detail = "API request failed"
            raise RuntimeError(f"{detail} (HTTP {response.status_code})")
        return response.json()
    except requests.RequestException as exc:
        raise RuntimeError(
            "Cannot reach the VPS database API. Check the tunnel URL and API service."
        ) from exc


def load_district_data(district_id: str):
    result = _post("/load", {"district_id": district_id})
    master = pd.DataFrame(result.get("master", []))
    shops = pd.DataFrame(result.get("shops", []))
    sales = pd.DataFrame(result.get("sales", []))
    if "Date" in sales:
        sales["Date"] = pd.to_datetime(sales["Date"], errors="coerce")
    return master, shops, sales


def save_transaction_verification(
    district_id,
    transaction_uid,
    status,
    observed_quantity,
    comments,
):
    result = _post(
        "/transaction-verification",
        {
            "district_id": str(district_id),
            "transaction_uid": int(transaction_uid),
            "status": str(status),
            "observed_quantity": int(observed_quantity),
            "comments": str(comments or ""),
        },
    )
    return result.get("verification_uid")


def save_license_verification(
    district_id, license_uid, status, comments, details=None
):
    result = _post(
        "/license-verification",
        {
            "district_id": str(district_id),
            "license_uid": int(license_uid),
            "status": str(status),
            "comments": str(comments or ""),
            "details": details or {},
        },
    )
    return result.get("verification_uid")
