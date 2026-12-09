from __future__ import annotations
import hashlib, hmac, io, json
from pathlib import Path
import pandas as pd
import streamlit as st
import plotly.express as px

APP_DIR = Path(__file__).parent
DATA_PATH = APP_DIR / "data" / "demo_data.xlsx"

st.set_page_config(page_title="Arms Monitoring | Demo", page_icon="🛡️", layout="wide")

# ---------------- Authentication ----------------
def verify_password(password: str, user_record: dict) -> bool:
    """District-user demo passwords are literal values in this file.
    Admin passwords are PBKDF2 hashes in district_admins.json.
    """
    plain = user_record.get("password")
    if plain is not None:
        return hmac.compare_digest(str(password), str(plain))
    stored = str(user_record.get("password_hash", ""))
    try:
        algo, rounds, salt_hex, digest_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds)).hex()
        return hmac.compare_digest(actual, digest_hex)
    except Exception:
        return False


# DISTRICT USERS: edit these demo accounts directly in app.py.
# Passwords are intentionally simple for the synthetic demo ONLY.
# NEVER use plaintext passwords or admin123 in a real deployment.
DISTRICT_USERS = [
    {
        "username": "demo_user", "password": "admin123",
        "district_id": "SHAHJAHANPUR-DEMO", "district_name": "Shahjahanpur (Demo)",
        "type": "district_user", "active": True,
        "permissions": ["view_dashboard", "search_arms", "view_sales", "verify_sales"],
    },
    {
        "username": "demo_other_district", "password": "admin123",
        "district_id": "OTHER-DISTRICT-EMPTY", "district_name": "Other District (Empty Demo)",
        "type": "district_user", "active": True,
        "permissions": ["view_dashboard", "search_arms", "view_sales"],
    },
]


def get_admin_users():
    """Load district-admin accounts from a separate JSON file committed with demo code."""
    admin_file = APP_DIR / "district_admins.json"
    try:
        records = json.loads(admin_file.read_text(encoding="utf-8"))
        if not isinstance(records, list):
            return []
        return [{
            **record,
            "type": "district_admin",
            "permissions": ["view_dashboard", "search_arms", "view_sales", "verify_sales", "demo_admin"],
        } for record in records if isinstance(record, dict)]
    except (OSError, json.JSONDecodeError):
        return []


def get_users():
    return list(DISTRICT_USERS) + get_admin_users()


def login_screen():
    st.title("🛡️ Arms Monitoring App")
    st.caption("DEMO ENVIRONMENT · Synthetic data only · Not for operational decisions")
    st.info("Demo district-admin accounts are loaded from district_admins.json. District-user accounts (username, password, district and type) are configured in app.py. Demo district-user password: admin123.")
    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Login", use_container_width=True)
    if submitted:
        users = get_users()
        match = next((u for u in users if str(u.get("username", "")) == username and bool(u.get("active", True))), None)
        if match and verify_password(password, match):
            st.session_state["auth"] = {
                "username": str(match["username"]),
                "district_id": str(match["district_id"]),
                "district_name": str(match.get("district_name", match["district_id"])),
                "role": str(match.get("type", match.get("role", "district_user"))),
                "permissions": list(match.get("permissions", [])),
            }
            st.rerun()
        else:
            st.error("Invalid username or password.")


if "auth" not in st.session_state:
    login_screen()
    st.stop()

user = st.session_state["auth"]
if not DATA_PATH.exists():
    st.error("Demo workbook is missing. Expected data/demo_data.xlsx.")
    st.stop()

@st.cache_data
def load_demo_data(file_bytes: bytes):
    xls = pd.ExcelFile(io.BytesIO(file_bytes))
    required = {"Arms Master", "Shop Master", "Sales"}
    if not required.issubset(set(xls.sheet_names)):
        raise ValueError(f"Workbook must contain sheets: {', '.join(sorted(required))}")
    master = pd.read_excel(xls, "Arms Master", dtype=str).fillna("")
    shops = pd.read_excel(xls, "Shop Master", dtype=str).fillna("")
    sales = pd.read_excel(xls, "Sales", dtype=str).fillna("")
    sales["Quantity"] = pd.to_numeric(sales.get("Quantity", 0), errors="coerce").fillna(0).astype(int)
    sales["Date"] = pd.to_datetime(sales.get("Date"), errors="coerce")
    return master, shops, sales

try:
    master_all, shops_all, sales_all = load_demo_data(DATA_PATH.read_bytes())
except Exception as exc:
    st.error(f"Unable to load demo data: {exc}")
    st.stop()

# Tenant scope is derived exclusively from the authenticated server-side user record.
district_id = user["district_id"]
master = master_all.loc[master_all["District ID"].astype(str) == district_id].copy()
shops = shops_all.loc[shops_all["District ID"].astype(str) == district_id].copy()
sales = sales_all.loc[sales_all["District ID"].astype(str) == district_id].copy()

st.sidebar.title("Arms Monitoring")
st.sidebar.caption("DEMO · Synthetic data only")
st.sidebar.write(f"**User:** {user['username']}")
st.sidebar.write(f"**District:** {user['district_name']}")
st.sidebar.write(f"**Role:** {user['role'].replace('_', ' ').title()}")
if st.sidebar.button("Logout", use_container_width=True):
    st.session_state.pop("auth", None)
    st.rerun()
st.sidebar.divider()
st.sidebar.warning("This public demo contains synthetic records only. Do not upload real licence, Aadhaar, contact, or evidence data.")

st.title("जिला शस्त्र निगरानी डैशबोर्ड")
st.caption(f"District workspace: {user['district_name']} · Dataset scope is enforced using the authenticated district account.")

# Filters are applied only after district scoping.
with st.sidebar.expander("Filters", expanded=True):
    stations = sorted([x for x in master.get("Police Station", pd.Series(dtype=str)).astype(str).unique() if x])
    selected_stations = st.multiselect("थाना", stations, default=stations)
    shop_names = sorted([x for x in shops.get("Shop Name", pd.Series(dtype=str)).astype(str).unique() if x])
    selected_shops = st.multiselect("Arms shop", shop_names, default=shop_names)

fm = master[master.get("Police Station", pd.Series(index=master.index, dtype=str)).isin(selected_stations)] if len(master) else master
fs = shops[shops.get("Shop Name", pd.Series(index=shops.index, dtype=str)).isin(selected_shops)] if len(shops) else shops
sale_shop_ids = set(fs.get("Shop ID", pd.Series(dtype=str)).astype(str))
fsa = sales[sales.get("Shop ID", pd.Series(index=sales.index, dtype=str)).astype(str).isin(sale_shop_ids)] if len(sales) else sales

k1, k2, k3, k4 = st.columns(4)
k1.metric("Arms licence records", f"{len(fm):,}")
k2.metric("Weapons listed", f"{fm.get('Weapon Number', pd.Series(dtype=str)).replace('', pd.NA).nunique():,}")
k3.metric("Arms shops", f"{len(fs):,}")
k4.metric("Ammunition sale entries", f"{len(fsa):,}")

tab_labels = ["Overview", "Arms Search", "Shops", "Ammunition Sales", "Sale Verification"]
if user["role"] == "district_admin":
    tab_labels.append("Demo Data QA")
tabs = st.tabs(tab_labels)
t_overview, t_arms, t_shops, t_sales, t_verify = tabs[:5]
t_admin = tabs[5] if len(tabs) > 5 else None

with t_overview:
    left, right = st.columns(2)
    with left:
        if len(fm):
            counts = fm.groupby("Police Station", dropna=False).size().reset_index(name="Records").sort_values("Records", ascending=False)
            st.subheader("थाना-वार शस्त्र रिकॉर्ड")
            st.plotly_chart(px.bar(counts, x="Police Station", y="Records", text_auto=True), use_container_width=True)
        else:
            st.info("No arms records in this district workspace.")
    with right:
        if len(fsa):
            shop_counts = fsa.groupby("Shop Name", dropna=False).size().reset_index(name="Sales")
            st.subheader("दुकान-वार बिक्री प्रविष्टियाँ")
            st.plotly_chart(px.bar(shop_counts, x="Shop Name", y="Sales", text_auto=True), use_container_width=True)
        else:
            st.info("No sales records in this district workspace.")
    if len(fsa):
        st.subheader("Ammunition quantity trend")
        trend = fsa.dropna(subset=["Date"]).groupby(fsa["Date"].dt.date)["Quantity"].sum().reset_index(name="Quantity")
        if len(trend):
            st.plotly_chart(px.line(trend, x="Date", y="Quantity", markers=True), use_container_width=True)

with t_arms:
    st.subheader("शस्त्र लाइसेंस खोज")
    q = st.text_input("Search UIN / name / weapon no. / thana / address", key="arms_search")
    view = fm.copy()
    if q.strip():
        searchable = [c for c in ["UIN", "Application Name", "Relation Name", "Police Station", "Present Address", "Weapon Number", "Weapon", "Licence Number / Area Validity"] if c in view]
        mask = pd.Series(False, index=view.index)
        for c in searchable:
            mask |= view[c].astype(str).str.contains(q.strip(), case=False, na=False)
        view = view[mask]
    cols = [c for c in ["UIN", "Application Name", "Relation Name", "Police Station", "Licence Number / Area Validity", "Valid Up To", "Present Address", "Weapon Number", "Weapon", "Contact No."] if c in view]
    st.dataframe(view[cols], use_container_width=True, hide_index=True)
    st.download_button("Download filtered demo records (CSV)", view[cols].to_csv(index=False).encode("utf-8-sig"), "arms_search_demo.csv", "text/csv")

with t_shops:
    st.subheader("Arms shop records")
    st.dataframe(fs.drop(columns=["District ID"], errors="ignore"), use_container_width=True, hide_index=True)
    if len(fs):
        st.download_button("Download shops (CSV)", fs.drop(columns=["District ID"], errors="ignore").to_csv(index=False).encode("utf-8-sig"), "shops_demo.csv", "text/csv")

with t_sales:
    st.subheader("Ammunition sale records")
    if len(fsa):
        c1, c2 = st.columns(2)
        with c1:
            types = sorted(fsa["Ammunition Type"].dropna().astype(str).unique())
            type_filter = st.multiselect("Ammunition category", types, default=types)
        with c2:
            min_date = fsa["Date"].min().date() if fsa["Date"].notna().any() else None
            max_date = fsa["Date"].max().date() if fsa["Date"].notna().any() else None
            date_range = st.date_input("Date range", value=(min_date, max_date) if min_date and max_date else ())
        vf = fsa[fsa["Ammunition Type"].astype(str).isin(type_filter)]
        if isinstance(date_range, tuple) and len(date_range) == 2:
            vf = vf[vf["Date"].dt.date.between(date_range[0], date_range[1])]
        st.dataframe(vf.drop(columns=["District ID"], errors="ignore"), use_container_width=True, hide_index=True)
        st.metric("Filtered ammunition quantity", int(vf["Quantity"].sum()))
        st.download_button("Download filtered sales (CSV)", vf.drop(columns=["District ID"], errors="ignore").to_csv(index=False).encode("utf-8-sig"), "sales_demo.csv", "text/csv")
    else:
        st.info("No sales records available for this district.")

with t_verify:
    st.subheader("Ammunition sale verification – demo workflow")
    st.caption("Demonstration only: verification entries and uploaded images remain in this browser session and are not persisted.")
    if len(fsa):
        options = fsa["Transaction ID"].astype(str).tolist()
        txn = st.selectbox("Select transaction", options)
        rec = fsa.loc[fsa["Transaction ID"].astype(str) == txn].iloc[0]
        st.write({k: str(rec[k]) for k in ["Transaction ID", "Shop Name", "Date", "UIN", "Name", "Weapon Type", "Ammunition Type", "Quantity"] if k in rec})
        with st.form("verification_form"):
            status = st.selectbox("Verification status", ["Pending", "Verified", "Discrepancy", "Inconclusive"])
            observed = st.number_input("Quantity observed on physical licence / register", min_value=0, step=1)
            remarks = st.text_area("Remarks")
            evidence = st.file_uploader("Evidence image (synthetic/demo image only)", type=["jpg", "jpeg", "png"])
            save = st.form_submit_button("Save demo verification")
        if save:
            st.session_state.setdefault("demo_verifications", {})[txn] = {
                "status": status, "observed_quantity": int(observed), "remarks": remarks,
                "evidence_filename": evidence.name if evidence else "Not attached"
            }
            st.success("Saved in this session only. It will be lost when the session resets.")
        if st.session_state.get("demo_verifications"):
            st.subheader("Session verification log")
            log = pd.DataFrame([{"Transaction ID": k, **v} for k, v in st.session_state["demo_verifications"].items()])
            st.dataframe(log, use_container_width=True, hide_index=True)
    else:
        st.info("No sale transactions in this district workspace.")

if t_admin is not None:
    with t_admin:
        st.subheader("Demo data and deployment controls")
        st.warning("Community Cloud deployment is intentionally limited to anonymised synthetic data. Do not upload production Excel files here.")
        st.write("**District isolation:** all three datasets are filtered server-side using the authenticated account's district_id before any table, metric, search, or export is rendered.")
        st.write("**Persistence:** Community Cloud demo verification is session-only. This MVP does not provide durable operational storage or a production audit trail.")
        qa = pd.DataFrame([
            ["Environment", "DEMO ONLY"],
            ["Master rows visible to this account", len(master)],
            ["Shop rows visible to this account", len(shops)],
            ["Sales rows visible to this account", len(sales)],
            ["District ID", district_id],
            ["User role", user["role"]],
        ], columns=["Check", "Result"])
        st.dataframe(qa, use_container_width=True, hide_index=True)
        if user["role"] == "district_admin":
            st.success("District administrator permissions are active for this district-scoped demo account.")
