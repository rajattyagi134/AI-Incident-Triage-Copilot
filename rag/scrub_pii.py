import os
import re
import pandas as pd

# Regex patterns tailored for IT / ServiceNow ticket text
PII_PATTERNS = [
    # Email addresses -> <EMAIL>
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"), "<EMAIL>"),
    
    # IPv4 addresses (e.g., 10.24.118.42) -> <IP_ADDRESS>
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<IP_ADDRESS>"),
    
    # Phone numbers (Indian +91 / 10-digit & international formats) -> <PHONE>
    (re.compile(r"(?:\+91[\-\s]?|0)?[6-9]\d{9}\b|\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b"), "<PHONE>"),
    
    # Passwords / Secrets / API keys in key=value or key: value logs -> <REDACTED_SECRET>
    (re.compile(r"(?i)(password|passwd|pwd|secret|token|api[_-]?key)\s*[:=]\s*['\"]?[^\s'\",;]+['\"]?"), r"\1=<REDACTED_SECRET>"),
    
    # Employee / User IDs (e.g., EMP12345, user_id: 98765, lanid: ab12345) -> <USER_ID>
    (re.compile(r"(?i)\b(?:emp(?:loyee)?[_\s-]?id|user[_\s-]?id|lan[_\s-]?id|uid)\s*[:=#]?\s*[A-Za-z0-9_-]+\b"), "<USER_ID>"),
    
    # Hostnames / FQDNs ending in internal domains (optional: keeps service context safe)
    (re.compile(r"\b[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+\.(?:corp|internal|local|lan)\b"), "<INTERNAL_HOST>"),
]

# Phrases indicating tickets with no useful resolution knowledge
NOISE_PHRASES = [
    "duplicate ticket",
    "duplicate incident",
    "closed as duplicate",
    "no action taken",
    "resolved on its own",
    "user confirmed working",
    "cancelled by user",
]

TEXT_COLUMNS = [
    "Short description",
    "Description",
    "Close notes / Workaround",
]


def mask_text(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        return ""
    cleaned = text
    for pattern, replacement in PII_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def scrub_servicenow_excel(
    input_path: str = "data/servicenow_incidents_raw.xlsx",
    output_path: str = "data/servicenow_incidents.xlsx",
):
    if not os.path.exists(input_path):
        raise FileNotFoundError(
            f"Raw Excel file not found at '{input_path}'. "
            "Rename your raw ServiceNow export to 'servicenow_incidents_raw.xlsx' first."
        )

    df = pd.read_excel(input_path).fillna("")
    df.columns = [str(c).strip() for c in df.columns]
    initial_count = len(df)

    # 1. Drop rows with empty resolution notes
    if "Close notes / Workaround" in df.columns:
        df = df[df["Close notes / Workaround"].astype(str).str.strip() != ""]

    # 2. Drop noise / duplicate tickets
    if "Close notes / Workaround" in df.columns:
        pattern = "|".join(re.escape(p) for p in NOISE_PHRASES)
        df = df[~df["Close notes / Workaround"].str.lower().str.contains(pattern, na=False)]

    # 3. Drop 'Resolved Communication' column if present (often contains user names/greetings)
    cols_to_drop = [c for c in df.columns if c.lower().startswith("resolved communica")]
    if cols_to_drop:
        df = df.drop(columns=cols_to_drop)

    # 4. Mask PII across free-text fields
    for col in TEXT_COLUMNS:
        if col in df.columns:
            df[col] = df[col].apply(mask_text)

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    df.to_excel(output_path, index=False)

    print(f"[SUCCESS] Scrubbed {initial_count} -> {len(df)} clean, PII-masked incidents.")
    print(f"[SAVED] Clean dataset written to: {output_path}")


if __name__ == "__main__":
    scrub_servicenow_excel()
