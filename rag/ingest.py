import os
import glob
import hashlib
import argparse
import pandas as pd
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_chroma import Chroma
from app.config import settings, get_embeddings
from rag.scrub_pii import mask_text


def load_servicenow_tickets(file_path: str) -> list[Document]:
    """Loads ServiceNow Excel (.xlsx) or CSV exports using exact UI column headers."""
    if not os.path.exists(file_path):
        print(f"[WARN] File not found at {file_path}. Skipping ticket ingestion.")
        return []

    if file_path.endswith(".xlsx"):
        df = pd.read_excel(file_path, dtype=str).fillna("")
    else:
        df = pd.read_csv(file_path, dtype=str).fillna("")

    df.columns = [str(c).strip() for c in df.columns]

    if "Close notes / Workaround" in df.columns:
        df = df[df["Close notes / Workaround"].str.strip() != ""]

    documents = []
    for _, row in df.iterrows():
        ci = row.get("Configuration item", "").strip()
        biz_service = row.get("Business / Technical Service", "").strip()
        # Truncate overly long stack traces to stay well within embedding context limits
        description = mask_text(row.get("Description", "")[:1500])
        close_notes = mask_text(row.get("Close notes / Workaround", "")[:1500])
        short_description = mask_text(row.get("Short description", ""))
        biz_service = mask_text(biz_service)
        ci = mask_text(ci)
        service_name = ci if ci else (biz_service if biz_service else "Unknown")
        assignment_group = mask_text(row.get("Assignment group", "L2-Support").strip())

        content = (
            f"Incident ID: {row.get('Number', 'N/A')}\n"
            f"Business/Technical Service: {biz_service or 'N/A'}\n"
            f"Configuration Item (CI): {ci or 'N/A'}\n"
            f"Short Description: {short_description}\n"
            f"Error Symptoms: {description}\n"
            f"Resolution Code: {row.get('Resolution code', '')}\n"
            f"Verified Resolution / Workaround: {close_notes}"
        )

        metadata = {
            "source_type": "servicenow_ticket",
            "ticket_number": row.get("Number", "N/A").strip(),
            "service": service_name.lower(),
            "assignment_group": assignment_group,
        }

        documents.append(Document(page_content=content, metadata={**metadata, "source_id": row.get("Number", "").strip()}))

    print(f"[INFO] Loaded {len(documents)} resolved ServiceNow tickets from {file_path}.")
    return documents


def load_sop_runbooks(sop_dir: str) -> list[Document]:
    """Loads Markdown SOP runbooks and chunks them cleanly."""
    md_files = glob.glob(os.path.join(sop_dir, "*.md"))
    if not md_files:
        print(f"[WARN] No SOP markdown files found in {sop_dir}.")
        return []

    raw_docs = []
    for file_path in md_files:
        with open(file_path, "r", encoding="utf-8") as f:
            text = f.read()
        raw_docs.append(
            Document(
                page_content=text,
                metadata={
                    "source_type": "sop_runbook",
                    "filename": os.path.basename(file_path),
                    "source_id": os.path.basename(file_path),
                },
            )
        )

    splitter = RecursiveCharacterTextSplitter(chunk_size=800, chunk_overlap=120)
    chunks = splitter.split_documents(raw_docs)
    print(f"[INFO] Loaded & split {len(md_files)} SOPs into {len(chunks)} chunks.")
    return chunks


def run_ingestion(
    ticket_path: str = "data/servicenow_incidents.xlsx",
    sop_dir: str = "data/sops",
    batch_size: int = 25,
    replace_collection: bool = True,
):
    print(f"[INFO] Initializing embeddings via provider: {settings.LLM_PROVIDER.upper()}")
    embeddings = get_embeddings()

    ticket_docs = load_servicenow_tickets(ticket_path)
    sop_docs = load_sop_runbooks(sop_dir)
    all_docs = ticket_docs + sop_docs

    if not all_docs:
        print("[ERROR] No documents found to ingest. Check your data/ folder.")
        return

    vectorstore = Chroma(
        collection_name=settings.CHROMA_COLLECTION_NAME,
        embedding_function=embeddings,
        persist_directory=settings.CHROMA_PERSIST_DIR,
    )

    # Rebuild this project's collection by default so removed or edited source rows do not linger.
    if replace_collection:
        existing_ids = vectorstore.get().get("ids", [])
        for start in range(0, len(existing_ids), 500):
            vectorstore.delete(ids=existing_ids[start : start + 500])

    total = len(all_docs)
    for start in range(0, total, batch_size):
        batch = all_docs[start : start + batch_size]
        ids = []
        for doc in batch:
            stable_source = str(doc.metadata.get("source_id", doc.metadata.get("filename", "unknown")))
            if doc.metadata.get("source_type") == "servicenow_ticket":
                digest = hashlib.sha256(("ticket\0" + stable_source).encode("utf-8")).hexdigest()
            else:
                digest = hashlib.sha256((stable_source + "\0" + doc.page_content).encode("utf-8")).hexdigest()
            ids.append(digest)
        vectorstore.add_documents(batch, ids=ids)
        print(f"[PROGRESS] Embedded {min(start + batch_size, total)} / {total} documents...")

    print(
        f"[SUCCESS] Ingested {total} total chunks into ChromaDB "
        f"at '{settings.CHROMA_PERSIST_DIR}'."
    )
    return vectorstore


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build or update the local incident knowledge collection")
    parser.add_argument("--append", action="store_true", help="Upsert without removing records not present in source files")
    args = parser.parse_args()
    run_ingestion(replace_collection=not args.append)
