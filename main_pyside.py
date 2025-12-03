import os, sys, re, time, math, traceback, random, json, platform
from typing import List, Optional, Tuple
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QPushButton, QLineEdit, QPlainTextEdit,
    QVBoxLayout, QHBoxLayout, QFileDialog, QMessageBox, QProgressDialog, QScrollArea,
    QGroupBox, QRadioButton, QButtonGroup, QSpinBox, QSlider, QDialog, QTextEdit
)
from PySide6.QtCore import Qt, QThread, Signal, QTimer

from pypdf import PdfReader
from rapidfuzz import fuzz
import shutil

# Check if tesseract.exe exists (for OCR support)
def tesseract_installed():
    return shutil.which("tesseract") is not None

# Optional: OCR fallback
try:
    from pdf2image import convert_from_path
    import pytesseract
    from PIL import Image
    HAS_OCR = tesseract_installed()
except Exception:
    HAS_OCR = False

# Optional: PDF export
try:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    from reportlab.lib.utils import simpleSplit
    HAS_REPORTLAB = True
except Exception:
    HAS_REPORTLAB = False

import requests

# -------------------------
# PERSONALIZATION / CONFIG
# -------------------------
APP_OWNER_NAME = "Cyber Wraith"
APP_TITLE = f"{APP_OWNER_NAME} — Exam Trainer"

# No hard-coded key here; load from config or env at startup
GROQ_API_KEY = ""

GROQ_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
MODEL_NAME = "llama-3.1-8b-instant"

# Strict generation params
STRICT_TEMP = 0.10
STRICT_TOP_P = 0.75
STRICT_RETRIES = 5
STRICT_MAX_TOKENS_PER_Q = 320

# ETA estimate tuning
EST_TOKENS_PER_SEC = 600.0

MIN_CHARS_PER_QUESTION = 300
DUP_SIM_THRESH = 75

MIN_TIME_BETWEEN_GENERATIONS = 55
_last_generation_time = 0.0

MAX_429_RETRIES = 4
BACKOFF_BASE = 1.2

# Payload / context safety
MAX_CONTEXT_CHARS = 45000
SINGLE_CONTEXT_WINDOW = 4000

# -------------------------
# Config file locations (Option A: OS AppData)
# -------------------------
def get_config_dir() -> Path:
    system = platform.system().lower()
    if system == "windows":
        base = os.environ.get("APPDATA", None)
        if not base:
            base = str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "ExamTrainer"
    elif system == "darwin":
        return Path.home() / "Library" / "Application Support" / "ExamTrainer"
    else:
        return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ExamTrainer"

def get_config_path() -> Path:
    return get_config_dir() / "config.json"

def load_config() -> dict:
    cfg_path = get_config_path()
    if cfg_path.exists():
        try:
            with cfg_path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_config(cfg: dict):
    cfg_dir = get_config_dir()
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = get_config_path()
    with cfg_path.open("w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)

def delete_config():
    try:
        cfg_path = get_config_path()
        if cfg_path.exists():
            cfg_path.unlink()
    except Exception:
        pass

# -------------------------
# Groq API Key Dialog (Option 2: full custom dialog)
# -------------------------
class GroqKeyDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Groq API Key Required")
        self.resize(560, 320)
        self._build_ui()
        self.key_value = ""

    def _build_ui(self):
        v = QVBoxLayout(self)
        instr = QLabel(
            "To use this feature, the app needs a Groq API key.\n\n"
            "How to get one:\n"
            "1. Open https://console.groq.com\n"
            "2. Sign in or create a free account\n"
            "3. Go to 'API Keys'\n"
            "4. Click 'Create API Key' and copy it (you can only view it once)\n"
            "5. Paste the key below and click Save\n\n"
            "We never upload or expose your API key. It is stored locally on your device."
        )
        instr.setWordWrap(True)
        v.addWidget(instr)

        self.key_input = QLineEdit(self)
        self.key_input.setPlaceholderText("Paste your Groq API key here")
        v.addWidget(self.key_input)

        help_text = QLabel("Tip: Use a password manager to store your key. You can remove or replace the key later.")
        help_text.setStyleSheet("color: gray; font-size:11px;")
        v.addWidget(help_text)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        save_btn = QPushButton("Save & Continue")
        save_btn.setStyleSheet("background-color:#0b74de;color:white; padding:8px;")
        save_btn.clicked.connect(self.on_save)
        exit_btn = QPushButton("Exit App")
        exit_btn.clicked.connect(self.on_exit)
        btn_row.addWidget(save_btn)
        btn_row.addWidget(exit_btn)
        v.addLayout(btn_row)

    def on_save(self):
        key = (self.key_input.text() or "").strip()
        if not key:
            QMessageBox.warning(self, "No key", "Please paste your Groq API key before continuing.")
            return
        cfg = load_config()
        cfg["GROQ_API_KEY"] = key
        try:
            save_config(cfg)
            self.key_value = key
            QMessageBox.information(self, "Saved", "API key saved locally. The app will continue.")
            self.accept()
        except Exception as e:
            QMessageBox.critical(self, "Save failed", f"Could not save API key: {e}")

    def on_exit(self):
        self.reject()

# -------------------------
# API Key Manager Dialog
# -------------------------
class ApiKeyManagerDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Manage Groq API Key")
        self.resize(500, 300)
        self._build_ui()
        self.load_status()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        info = QLabel(
            "Manage your Groq API key.\n\n"
            "• Replace: Set a new API key\n"
            "• Delete: Remove stored key (app will ask again on next launch)\n"
            "• Open Config Folder: View where your key is stored\n"
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        self.status_label = QLabel("Status: Loading...")
        self.status_label.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.status_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch()

        replace_btn = QPushButton("Replace Key")
        replace_btn.setStyleSheet("background-color:#0b74de;color:white;padding:6px;")
        replace_btn.clicked.connect(self.replace_key)
        btn_row.addWidget(replace_btn)

        del_btn = QPushButton("Delete Key")
        del_btn.setStyleSheet("background-color:#d93f3f;color:white;padding:6px;")
        del_btn.clicked.connect(self.delete_key)
        btn_row.addWidget(del_btn)

        layout.addLayout(btn_row)

        open_btn = QPushButton("Open Config Folder")
        open_btn.clicked.connect(self.open_folder)
        layout.addWidget(open_btn)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.close)
        layout.addWidget(close_btn)

    def load_status(self):
        cfg = load_config()
        key = cfg.get("GROQ_API_KEY", "")
        if not key:
            self.status_label.setText("Status: No API key stored.")
            return
        masked = "•" * max(0, len(key) - 4) + key[-4:]
        self.status_label.setText(f"Stored Key: {masked}")

    def replace_key(self):
        dlg = GroqKeyDialog(self)
        if dlg.exec() == QDialog.Accepted:
            QMessageBox.information(self, "Replaced", "API key successfully replaced.")
            self.load_status()

    def delete_key(self):
        confirm = QMessageBox.question(
            self,
            "Delete Key?",
            "Are you sure you want to delete the stored API key?\n\n"
            "You will be asked for a new one on next launch.",
            QMessageBox.Yes | QMessageBox.No
        )
        if confirm == QMessageBox.Yes:
            delete_config()
            self.load_status()
            QMessageBox.information(self, "Deleted", "API key removed.")

    def open_folder(self):
        folder = str(get_config_dir())
        try:
            if platform.system().lower() == "windows":
                os.startfile(folder)
            elif platform.system().lower() == "darwin":
                os.system(f'open "{folder}"')
            else:
                os.system(f'xdg-open "{folder}"')
        except Exception as e:
            QMessageBox.warning(self, "Open folder failed", f"Could not open folder: {e}")

# -------------------------
# Prompt templates (strict)
# -------------------------
SYSTEM_MSG = (
    "You are an expert author of professional board-exam multiple-choice questions. "
    "Use ONLY the provided CONTEXT. Produce concise, high-quality MCQs suitable for high-stakes tests. "
    "Rules: produce EXACTLY one correct option (A-D). Do NOT create multi-select items, True/False, or 'All of the above'."
)

BULK_INSTRUCTIONS = (
    "INSTRUCTIONS:\n"
    "1) Produce EXACTLY {count} items named Q1...Q{count}.\n"
    "2) Output format EXACTLY (no commentary):\n"
    "Q#: <one concise question sentence>\n"
    "A) <option>\n"
    "B) <option>\n"
    "C) <option>\n"
    "D) <option>\n"
    "ANSWER: <A/B/C/D>\n"
    "3) Only MCQ (A-D). No True/False, no 'All of the above', no multi-answer.\n"
    "4) If the context cannot support a question, output: Q#: INSUFFICIENT CONTEXT and ANSWER: INS\n"
)

SINGLE_INSTRUCTION = (
    "Generate ONE professional MCQ (A-D) from CONTEXT. Output in the same format:\n"
    "Q1: <question>\nA) ...\nB) ...\nC) ...\nD) ...\nANSWER: <A/B/C/D>\n"
)

# -------------------------
# Utilities
# -------------------------
def parse_page_range(s: str) -> Optional[List[int]]:
    if not s:
        return None
    s = s.strip().lower()
    if s in ("full", "all", ""):
        return None
    parts = s.split(",")
    pages = []
    for p in parts:
        p = p.strip()
        if "-" in p:
            try:
                a,b = p.split("-",1)
                a=int(a); b=int(b)
                if a<=0 or b<=0 or b<a: return None
                pages.extend(range(a,b+1))
            except:
                return None
        else:
            try:
                n=int(p)
                if n<=0: return None
                pages.append(n)
            except:
                return None
    return sorted(set(pages))

def extract_text_from_pdf(pdf_path: str, page_numbers: Optional[List[int]] = None) -> Tuple[str, List[str]]:
    try:
        reader = PdfReader(pdf_path)
    except Exception as e:
        raise RuntimeError(f"Cannot open PDF: {e}")
    total = len(reader.pages)
    pages_to = list(range(1, total+1))
    if page_numbers:
        pages_to = [p for p in page_numbers if 1 <= p <= total]
        if not pages_to:
            pages_to = list(range(1, total+1))
    page_texts = []
    for i in pages_to:
        try:
            txt = reader.pages[i-1].extract_text() or ""
        except Exception:
            txt = ""
        if txt and txt.strip():
            lines=[ln.strip() for ln in txt.splitlines() if ln.strip()]
            lines=[ln for ln in lines if not re.match(r'^(page\s*)?\d+(\s+of\s+\d+)?$', ln.lower())]
            page_texts.append("\n".join(lines))
        else:
            page_texts.append("")
    combined = "\n\n".join([p for p in page_texts if p.strip()])
    return combined, page_texts

def ocr_pdf_to_text(pdf_path: str, page_numbers: Optional[List[int]] = None, dpi:int=200) -> Tuple[str, List[str]]:
    if not HAS_OCR:
        return "", []
    try:
        images = convert_from_path(pdf_path, dpi=dpi)
    except Exception:
        return "", []
    total = len(images)
    pages_to = list(range(total))
    if page_numbers:
        pages_to = [p-1 for p in page_numbers if 1 <= p <= total]
        if not pages_to:
            pages_to = list(range(total))
    page_texts=[]
    for idx in pages_to:
        try:
            txt = pytesseract.image_to_string(images[idx])
        except Exception:
            txt = ""
        page_texts.append(txt.strip() if txt else "")
    combined = "\n\n".join([p for p in page_texts if p.strip()])
    return combined, page_texts

def normalize_text(s: str) -> str:
    return re.sub(r'[^\w\s]', '', (s or "").strip().lower())

def is_similar(a: str, b: str, thresh: int = DUP_SIM_THRESH) -> bool:
    if not a or not b: return False
    return fuzz.token_set_ratio(normalize_text(a), normalize_text(b)) >= thresh

def find_source_page_for_question(question: str, page_texts: List[str]) -> Optional[int]:
    best_score = 0
    best_page = None
    qnorm = normalize_text(question)
    for idx, ptext in enumerate(page_texts):
        if not ptext: continue
        score = fuzz.partial_ratio(qnorm, normalize_text(ptext))
        if score > best_score:
            best_score = score
            best_page = idx + 1
    if best_score >= 45:
        return best_page
    return None

# -------------------------
# Groq Chat call with 401 detection, 429/backoff & client-side cooldown
# -------------------------
def _wait_for_rate_limit():
    global _last_generation_time
    now = time.time()
    delta = now - _last_generation_time
    if delta < MIN_TIME_BETWEEN_GENERATIONS:
        wait = MIN_TIME_BETWEEN_GENERATIONS - delta
        time.sleep(wait)

def groq_chat_generate(messages: List[dict], max_tokens:int=512, temperature:float=STRICT_TEMP, top_p:float=STRICT_TOP_P, timeout: int = 120) -> str:
    global GROQ_API_KEY
    if not GROQ_API_KEY or GROQ_API_KEY.strip() == "":
        cfg = load_config()
        GROQ_API_KEY = os.environ.get("GROQ_API_KEY", cfg.get("GROQ_API_KEY", "") or "")
    if not GROQ_API_KEY or GROQ_API_KEY.strip() == "":
        raise RuntimeError("Groq API key not configured. Please set it via the app dialog or environment variable GROQ_API_KEY.")
    _wait_for_rate_limit()

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": MODEL_NAME,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "top_p": top_p
    }
    attempt = 0
    while True:
        attempt += 1
        try:
            resp = requests.post(GROQ_ENDPOINT, headers=headers, json=payload, timeout=timeout)

            # Handle invalid key directly
            if resp.status_code == 401:
                raise RuntimeError("API_KEY_INVALID")

            if resp.status_code == 429:
                raise requests.exceptions.HTTPError("429 Too Many Requests")

            if resp.status_code == 413:
                raise requests.exceptions.HTTPError("413 Payload Too Large")

            resp.raise_for_status()

            data = resp.json()
            global _last_generation_time
            _last_generation_time = time.time()

            if isinstance(data, dict):
                if "choices" in data and data["choices"]:
                    c = data["choices"][0]
                    if "message" in c and isinstance(c["message"], dict):
                        return (c["message"].get("content") or "").strip()
                    return (c.get("text") or "").strip()
                return (data.get("text") or data.get("output") or "").strip()
            return ""
        except RuntimeError as e:
            if str(e) == "API_KEY_INVALID":
                # bubble up a clear signal
                raise RuntimeError("API_KEY_INVALID")
            raise RuntimeError(f"Groq API error: {e}")
        except requests.exceptions.HTTPError as e:
            msg = str(e)
            if "429" in msg and attempt <= MAX_429_RETRIES:
                base_wait = (BACKOFF_BASE ** attempt)
                jitter = random.uniform(0, 0.5 * base_wait)
                wait_time = base_wait + jitter
                time.sleep(wait_time)
                continue
            if "413" in msg:
                raise RuntimeError("PAYLOAD_TOO_LARGE")
            raise RuntimeError(f"Groq API error: {e}")
        except Exception as e:
            if attempt <= 2:
                time.sleep(0.8 * attempt)
                continue
            raise RuntimeError(f"Groq API error: {e}")

# -------------------------
# Parse LLM output -> question blocks
# -------------------------
def parse_bulk_output(text: str, expected: int) -> List[str]:
    if not text:
        return []
    lines = text.splitlines()
    blocks=[]
    current=[]
    for ln in lines:
        m=re.match(r'^\s*Q\s*\d+\s*[:\.-]?', ln, flags=re.I)
        if m:
            if current:
                blocks.append("\n".join(current).strip()); current=[]
            current.append(ln.strip())
        else:
            if ln.strip()=="" and not current:
                continue
            current.append(ln)
    if current:
        blocks.append("\n".join(current).strip())
    if len(blocks) < expected:
        parts=[p.strip() for p in re.split(r'\n{2,}', text) if p.strip()]
        if len(parts) >= expected:
            blocks = parts[:expected]
    return blocks[:expected]

def parse_question_block(block: str) -> dict:
    lines=[ln.strip() for ln in block.splitlines() if ln.strip()]
    q_lines=[]; options=[]; correct=""
    for ln in lines:
        if re.match(r'^(answer|correct)\s*[:\s]', ln, flags=re.I):
            m=re.search(r'\b([A-D])\b', ln.upper())
            if m: correct=m.group(1)
            continue
        if re.match(r'^[A-D]\s*[)\.-]?\s*', ln, flags=re.I):
            options.append(ln); continue
        if re.match(r'^\s*Q\s*\d+\s*[:\.-]?', ln, flags=re.I):
            m=re.match(r'^\s*Q\s*\d+\s*[:\.-]?\s*(.*)', ln, flags=re.I)
            if m and m.group(1).strip(): q_lines.append(m.group(1).strip()); continue
        q_lines.append(ln)
    question_text=" ".join(q_lines).strip()
    if not options:
        joined=" ".join(lines)
        matches=re.findall(r'([A-D])\s*[)\.-]?\s*([^A-D]+?)(?=(?:\s+[A-D]\s*[)\.-]|\s*$))', joined)
        if matches:
            options=[f"{m[0]}) {m[1].strip()}" for m in matches][:4]
    cleaned=[]; letters=["A","B","C","D"]
    for i,opt in enumerate(options[:4]):
        text = re.sub(r'^[A-D]\s*[)\.-]?\s*', '', opt).strip()
        cleaned.append(f"{letters[len(cleaned)]}) {text}")
    while len(cleaned) < 4:
        cleaned.append(f"{letters[len(cleaned)]}) N/A")
    if not question_text:
        question_text = "INSUFFICIENT CONTEXT"
        correct = ""
    return {"raw": block, "question": question_text, "options": cleaned, "correct": (correct or ""), "source_page": None}

# main_pyside.py (FINAL, PART 2)
def validate_question(q: dict) -> bool:
    q_text = (q.get("question") or "").strip()
    if not q_text or q_text.upper().startswith("INSUFFICIENT"): return False
    if re.search(r'\bselect\b|\bchoose\b|\bselect\s+\d', q_text.lower()): return False
    opts = q.get("options",[])
    if len(opts) != 4: return False
    cor = (q.get("correct") or "").upper()
    if not re.match(r'^[A-D]$', cor): return False
    cor_text=""
    for o in opts:
        if o.startswith(cor):
            cor_text = o.split(')',1)[1].strip(); break
    if not cor_text or cor_text.lower() in ("n/a","na",""): return False
    for o in opts:
        label = o.split(')',1)[0].strip()
        text = o.split(')',1)[1].strip()
        if label == cor: continue
        if fuzz.token_set_ratio(normalize_text(cor_text), normalize_text(text)) >= 88: return False
        if normalize_text(text) == normalize_text(cor_text): return False
    return True

def estimate_eta_seconds(requested:int, max_tokens_per_q:int=STRICT_MAX_TOKENS_PER_Q) -> int:
    est_tokens = requested * max_tokens_per_q
    secs = max(3, int(est_tokens / EST_TOKENS_PER_SEC))
    return secs

def dedupe_questions(questions: List[dict]) -> List[dict]:
    kept=[]
    for q in questions:
        text = q.get("question","") + " " + " ".join(q.get("options",[]))
        if any(is_similar(text, k.get("question","")+" "+" ".join(k.get("options",[]))) for k in kept): continue
        kept.append(q)
    return kept

def generate_questions_groq(context:str, requested:int, pages_text:List[str], status_cb=None) -> List[dict]:
    if status_cb:
        eta = estimate_eta_seconds(requested)
        status_cb(f"Generating {requested} questions — ETA ~{eta//60}m {eta%60}s")
    nonce = f"\n\nVARIATION_NONCE: {random.randint(100000,999999)} {int(time.time())}"

    safe_context = context
    if len(safe_context) > MAX_CONTEXT_CHARS:
        safe_context = safe_context[:MAX_CONTEXT_CHARS]
    user_content = BULK_INSTRUCTIONS.format(count=requested) + "\n\nCONTEXT:\n" + safe_context + nonce
    messages = [
        {"role": "system", "content": SYSTEM_MSG},
        {"role": "user", "content": user_content}
    ]
    try:
        max_tokens = min(2000, 150 + requested * 120)
        raw = groq_chat_generate(messages, max_tokens=max_tokens, temperature=STRICT_TEMP, top_p=STRICT_TOP_P)
    except Exception as e:
        errtxt = str(e)
        if "API_KEY_INVALID" in errtxt:
            # bubble up clearly to the worker which will emit invalid_key status
            raise RuntimeError("API_KEY_INVALID")
        if "PAYLOAD_TOO_LARGE" in errtxt or "413" in errtxt or "Payload Too Large" in errtxt:
            repaired = []
            for i in range(requested):
                if len(context) <= SINGLE_CONTEXT_WINDOW:
                    small_ctx = context
                else:
                    pos = int((i / max(1, requested-1)) * (len(context) - SINGLE_CONTEXT_WINDOW)) if requested>1 else 0
                    small_ctx = context[pos:pos + SINGLE_CONTEXT_WINDOW]
                single_messages = [
                    {"role":"system","content":SYSTEM_MSG},
                    {"role":"user","content":SINGLE_INSTRUCTION + "\n\nCONTEXT:\n" + small_ctx + f"\n\nVARIATION_NONCE: fallback-{random.randint(1000,9999)}"}
                ]
                try:
                    out = groq_chat_generate(single_messages, max_tokens=350, temperature=STRICT_TEMP, top_p=STRICT_TOP_P)
                    bl = parse_bulk_output(out,1)
                    if bl:
                        repaired.append(parse_question_block(bl[0]))
                    else:
                        repaired.append({"raw":"","question":"INSUFFICIENT CONTEXT","options":["A) N/A","B) N/A","C) N/A","D) N/A"], "correct":"A", "source_page": None})
                except Exception:
                    repaired.append({"raw":"","question":"INSUFFICIENT CONTEXT","options":["A) N/A","B) N/A","C) N/A","D) N/A"], "correct":"A", "source_page": None})
            for q in repaired:
                try:
                    sp = find_source_page_for_question(q.get("question",""), pages_text)
                    q["source_page"] = sp
                except Exception:
                    q["source_page"] = None
            deduped = dedupe_questions(repaired)
            while len(deduped) < requested:
                deduped.append({"raw":"","question":"INSUFFICIENT CONTEXT","options":["A) N/A","B) N/A","C) N/A","D) N/A"], "correct":"A", "source_page": None})
            return deduped[:requested]
        raise RuntimeError(f"LLM bulk generation failed: {e}")

    blocks = parse_bulk_output(raw, requested)
    parsed = [parse_question_block(b) for b in blocks]
    validated=[]
    for idx,p in enumerate(parsed):
        if validate_question(p):
            validated.append(p)
        else:
            window = context[max(0, int(len(context)*(idx/requested))) : max(0, int(len(context)*(idx/requested))) + 2000] or context[:2000]
            single_messages = [
                {"role":"system","content":SYSTEM_MSG},
                {"role":"user","content":SINGLE_INSTRUCTION + "\n\nCONTEXT:\n" + window + f"\n\nVARIATION_NONCE: repair-{random.randint(1000,9999)}"}
            ]
            rep=None
            for attempt in range(STRICT_RETRIES):
                try:
                    out = groq_chat_generate(single_messages, max_tokens=STRICT_MAX_TOKENS_PER_Q, temperature=STRICT_TEMP, top_p=STRICT_TOP_P)
                except Exception:
                    out=""
                bl = parse_bulk_output(out,1)
                if bl:
                    pq = parse_question_block(bl[0])
                    if validate_question(pq):
                        rep = pq; break
            if rep:
                validated.append(rep)
            else:
                validated.append({"raw":"","question":"INSUFFICIENT CONTEXT","options":["A) N/A","B) N/A","C) N/A","D) N/A"], "correct":"A", "source_page": None})
    while len(validated) < requested:
        single_messages = [
            {"role":"system","content":SYSTEM_MSG},
            {"role":"user","content":SINGLE_INSTRUCTION + "\n\nCONTEXT:\n" + context[:2000] + f"\n\nVARIATION_NONCE: fill-{random.randint(1000,9999)}"}
        ]
        try:
            out = groq_chat_generate(single_messages, max_tokens=STRICT_MAX_TOKENS_PER_Q, temperature=STRICT_TEMP, top_p=STRICT_TOP_P)
        except Exception:
            out=""
        bl = parse_bulk_output(out,1)
        if bl:
            pq = parse_question_block(bl[0])
            if validate_question(pq):
                validated.append(pq); continue
        validated.append({"raw":"","question":"INSUFFICIENT CONTEXT","options":["A) N/A","B) N/A","C) N/A","D) N/A"], "correct":"A", "source_page": None})
    deduped = dedupe_questions(validated)
    attempts=0
    while len(deduped) < requested and attempts < requested*3:
        single_messages = [
            {"role":"system","content":SYSTEM_MSG},
            {"role":"user","content":SINGLE_INSTRUCTION + "\n\nCONTEXT:\n" + context[:2000] + f"\n\nVARIATION_NONCE: extra-{random.randint(1000,9999)}"}
        ]
        try:
            out = groq_chat_generate(single_messages, max_tokens=STRICT_MAX_TOKENS_PER_Q, temperature=STRICT_TEMP, top_p=STRICT_TOP_P)
        except Exception:
            out=""
        bl = parse_bulk_output(out,1)
        if bl:
            pq = parse_question_block(bl[0])
            if validate_question(pq) and not any(is_similar(pq['question'] + " " + " ".join(pq['options']), k['question'] + " " + " ".join(k['options'])) for k in deduped):
                deduped.append(pq)
        attempts += 1
    final = deduped[:requested]
    for q in final:
        try:
            sp = find_source_page_for_question(q.get("question",""), pages_text)
            q["source_page"] = sp
        except Exception:
            q["source_page"] = None
    random.shuffle(final)
    return final

# Worker thread
class GenerationWorker(QThread):
    progress = Signal(str)
    finished = Signal(object, object)
    def __init__(self, pdf_path: Optional[str], pasted_text: str, page_spec: Optional[List[int]], questions:int, time_min:int):
        super().__init__()
        self.pdf_path = pdf_path
        self.pasted_text = pasted_text
        self.page_spec = page_spec
        self.questions = questions
        self.time_min = time_min
    def run(self):
        try:
            text = (self.pasted_text or "").strip()
            pages_text = []
            
            if self.pdf_path:
                # ALWAYS use PDF text when a PDF is loaded
                text = ""   # force PDF extraction mode
                self.progress.emit("Preparing PDF pages...")

                combined = ""
                pages_text = []

                # Try extracting searchable text
                try:
                    combined, pages_text = extract_text_from_pdf(self.pdf_path, self.page_spec)
                except Exception:
                    combined = ""
                    pages_text = []

                # If searchable text too small → use OCR if available
                if not combined or len(combined.strip()) < 50:
                    if not HAS_OCR:
                        self.finished.emit("ocr_missing", None)
                        return

                    self.progress.emit("Performing OCR fallback...")
                    combined_ocr, pages_ocr = ocr_pdf_to_text(self.pdf_path, self.page_spec)

                    if combined_ocr and len(combined_ocr.strip()) > len(combined):
                        combined = combined_ocr
                        pages_text = pages_ocr

                text = combined or ""


            
            if not text or len(text.strip()) < 30:
                self.finished.emit("error", "No usable text found. Paste text or use a searchable PDF (or a longer PDF).")
                return
            safe_max = max(1, len(text) // MIN_CHARS_PER_QUESTION)
            if self.questions > safe_max:
                self.finished.emit("too_many", {"safe_max": safe_max})
                return
            self.progress.emit("Generating questions...")
            try:
                qs = generate_questions_groq(text, self.questions, pages_text, status_cb=lambda s: None)
            except Exception as e:
                if "API_KEY_INVALID" in str(e) or "API_KEY_INVALID" in repr(e):
                    self.finished.emit("invalid_key", None)
                    return
                raise
            valid = [q for q in qs if not (q.get("question","").upper().startswith("INSUFFICIENT"))]
            insuff = len(qs) - len(valid)
            self.finished.emit("ok", {"questions": qs, "time_min": self.time_min, "valid_count": len(valid), "insufficient_count": insuff})
        except Exception as e:
            tb = traceback.format_exc()
            self.finished.emit("error", f"{e}\n{tb}")

# Exam & Review UI (kept layout)
class ExamWindow(QWidget):
    def __init__(self, questions:List[dict], time_min:int):
        super().__init__()
        self.questions = questions
        self.time_min = time_min
        self.time_remaining = time_min*60 if time_min and time_min>0 else None
        self.timer = None
        self.answer_groups = {}
        self.setWindowTitle("Exam — Answer the Questions")
        self.resize(980,720)
        self._build_ui()
        if self.time_remaining is not None:
            self.start_timer()
    def _build_ui(self):
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel(f"Exam — {len(self.questions)} questions"))
        top.addStretch()
        self.timer_label = QLabel("--:--")
        top.addWidget(self.timer_label)
        layout.addLayout(top)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        container = QWidget(); vbox = QVBoxLayout(container)
        for i,q in enumerate(self.questions):
            gb = QGroupBox(f"Q{i+1}")
            gl = QVBoxLayout()
            qlabel = QLabel(q["question"]); qlabel.setWordWrap(True)
            gl.addWidget(qlabel)
            btn_group = QButtonGroup(gb)
            for opt in q["options"]:
                rb = QRadioButton(opt)
                btn_group.addButton(rb)
                gl.addWidget(rb)
            self.answer_groups[i] = (btn_group, q["options"])
            gb.setLayout(gl)
            vbox.addWidget(gb)
        vbox.addStretch()
        scroll.setWidget(container)
        layout.addWidget(scroll)
        bottom = QHBoxLayout(); bottom.addStretch()
        submit_btn = QPushButton("Submit Exam"); submit_btn.clicked.connect(self.on_submit)
        submit_btn.setStyleSheet("background-color:#0b74de;color:white; padding:8px;")
        bottom.addWidget(submit_btn)
        layout.addLayout(bottom)
    def start_timer(self):
        self.timer = QTimer(self); self.timer.timeout.connect(self._tick); self.timer.start(1000); self._update_timer()
    def _tick(self):
        if self.time_remaining is None: return
        self.time_remaining -= 1
        self._update_timer()
        if self.time_remaining <= 0:
            if self.timer: self.timer.stop()
            QMessageBox.information(self, "Time's up", "Time's up — submitting exam.")
            self.on_submit()
    def _update_timer(self):
        if self.time_remaining is None:
            self.timer_label.setText("No limit")
        else:
            m,s = divmod(self.time_remaining,60)
            self.timer_label.setText(f"Time left: {m:02d}:{s:02d}")
    def on_submit(self):
        if self.timer: self.timer.stop()
        results=[]; correct_count=0
        for i,q in enumerate(self.questions):
            group, opts = self.answer_groups[i]
            sel_btn = group.checkedButton()
            sel_text = sel_btn.text().strip() if sel_btn else ""
            ok, conf = is_answer_correct(q.get("correct",""), sel_text, opts)
            results.append({
                "index": i+1,
                "question": q["question"],
                "options": opts,
                "user_answer": sel_text,
                "correct_answer": q.get("correct",""),
                "is_correct": ok,
                "confidence": conf,
                "source_page": q.get("source_page")
            })
            if ok: correct_count += 1
        pct = round(correct_count / max(1, len(self.questions)) * 100, 2)
        self.close()
        self.review = ReviewWindow(results, correct_count, pct)
        self.review.show()

def is_answer_correct(correct_raw:str, user_answer_text:str, options:List[str]) -> Tuple[bool, float]:
    cor = (correct_raw or "").strip()
    ua = (user_answer_text or "").strip()
    if not cor: return False, 0.0
    cor_letter = cor.upper() if re.match(r'^[A-D]$', cor.upper()) else ""
    ua_letter = ""
    if ua:
        m = re.match(r'([A-D])', ua)
        if m: ua_letter = m.group(1)
    if ua_letter:
        return (ua_letter == cor_letter, 100.0 if ua_letter == cor_letter else 0.0)
    cor_text=""
    for o in options:
        if o.startswith(cor_letter):
            cor_text = o.split(')',1)[1].strip(); break
    if cor_text:
        score = fuzz.partial_ratio(normalize_text(cor_text), normalize_text(ua))
        return (score >= 90, float(score))
    return False, 0.0

class ReviewWindow(QWidget):
    def __init__(self, results:List[dict], correct_count:int, percent:float):
        super().__init__()
        self.results = results
        self.correct_count = correct_count
        self.percent = percent
        self.setWindowTitle("Results & Review")
        self.resize(940,720)
        self._build_ui()
    def _build_ui(self):
        layout = QVBoxLayout(self)
        header = QLabel(f"Score: {self.correct_count}/{len(self.results)} — {self.percent}%")
        header.setStyleSheet("font-weight:700; font-size:16px;")
        layout.addWidget(header)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        container = QWidget(); vbox = QVBoxLayout(container)
        for r in self.results:
            gb = QGroupBox(f"Q{r['index']}")
            gl = QVBoxLayout()
            gl.addWidget(QLabel(r["question"]))
            user_choice = (r.get("user_answer") or "").strip()
            cor_letter = (r.get("correct_answer") or "").upper()
            for opt in r["options"]:
                letter = opt.split(")",1)[0].strip()
                text = opt.split(")",1)[1].strip()
                lbl = QLabel(f"{letter}) {text}")
                lbl.setWordWrap(True)
                if letter == cor_letter:
                    lbl.setStyleSheet("color:#00cc44; font-weight:700;")
                elif user_choice and user_choice.startswith(letter) and letter != cor_letter:
                    lbl.setStyleSheet("color:#ff3333;")
                else:
                    lbl.setStyleSheet("")
                gl.addWidget(lbl)
            ua_text = r.get("user_answer","")
            cor_text = ""
            cor_letter = (r.get("correct_answer") or "").upper()
            if cor_letter:
                for o in r['options']:
                    if o.startswith(cor_letter):
                        cor_text = o
                        break
            gl.addWidget(QLabel(f"Your answer: {ua_text}"))
            gl.addWidget(QLabel(f"Correct answer: {cor_text or cor_letter}"))
            if r.get("source_page"):
                gl.addWidget(QLabel(f"Reference: Page {r['source_page']}"))
            gb.setLayout(gl); vbox.addWidget(gb)
        vbox.addStretch(); scroll.setWidget(container); layout.addWidget(scroll)
        bottom = QHBoxLayout(); bottom.addStretch()
        export_btn = QPushButton("Export (TXT/PDF)"); export_btn.clicked.connect(self.export_results)
        bottom.addWidget(export_btn); layout.addLayout(bottom)

    def export_results(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save results", "", "Text Files (*.txt);;PDF Files (*.pdf)")
        if not path: return
        try:
            if path.lower().endswith(".pdf") and HAS_REPORTLAB:
                c = canvas.Canvas(path, pagesize=letter); w,h=letter; margin=40
                usable_w = w - 2*margin
                header_text = f"{APP_OWNER_NAME} — Score: {self.correct_count}/{len(self.results)} — {self.percent}%"
                c.setFont("Helvetica-Bold",12); y = h - margin
                for line in simpleSplit(header_text, "Helvetica-Bold", 12, usable_w):
                    c.drawString(margin, y, line); y -= 16
                y -= 6
                c.setFont("Helvetica",10)
                for r in self.results:
                    q_heading = f"Q{r['index']}. {r['question']}"
                    for ln in simpleSplit(q_heading, "Helvetica", 10, usable_w):
                        if y < margin: c.showPage(); c.setFont("Helvetica",10); y = h - margin
                        c.drawString(margin, y, ln); y -= 14
                    for opt in r['options']:
                        for ln in simpleSplit(f"  {opt}", "Helvetica", 10, usable_w):
                            if y < margin: c.showPage(); c.setFont("Helvetica",10); y = h - margin
                            c.drawString(margin, y, ln); y -= 12
                    ua = r.get("user_answer","")
                    cor_letter = (r.get("correct_answer") or "").upper()
                    cor_text = cor_letter
                    if cor_letter:
                        for o in r['options']:
                            if o.startswith(cor_letter):
                                cor_text = o; break
                    for ln in simpleSplit(f"  Your answer: {ua}", "Helvetica", 10, usable_w):
                        if y < margin: c.showPage(); c.setFont("Helvetica",10); y = h - margin
                        c.drawString(margin, y, ln); y -= 12
                    for ln in simpleSplit(f"  Correct: {cor_text}", "Helvetica", 10, usable_w):
                        if y < margin: c.showPage(); c.setFont("Helvetica",10); y = h - margin
                        c.drawString(margin, y, ln); y -= 12
                    if r.get("source_page"):
                        for ln in simpleSplit(f"  Reference: Page {r.get('source_page')}", "Helvetica", 10, usable_w):
                            if y < margin: c.showPage(); c.setFont("Helvetica",10); y = h - margin
                            c.drawString(margin, y, ln); y -= 12
                    y -= 8
                c.save(); QMessageBox.information(self,"Exported",f"Exported to {path}"); return
            else:
                with open(path,"w",encoding="utf-8") as f:
                    f.write(f"{APP_OWNER_NAME} — Score: {self.correct_count}/{len(self.results)} — {self.percent}%\n\n")
                    for r in self.results:
                        f.write(f"Q{r['index']}\n{r['question']}\n")
                        for opt in r['options']:
                            f.write(f"{opt}\n")
                        f.write(f"Your answer: {r.get('user_answer','')}\n")
                        cor_letter = (r.get("correct_answer") or "").upper()
                        cor_text = cor_letter
                        if cor_letter:
                            for o in r['options']:
                                if o.startswith(cor_letter):
                                    cor_text = o; break
                        f.write(f"Correct: {cor_text}\n")
                        if r.get("source_page"):
                            f.write(f"Reference: Page {r.get('source_page')}\n")
                        f.write("\n")
                QMessageBox.information(self,"Exported",f"Exported to {path}")
        except Exception as e:
            QMessageBox.critical(self,"Export failed", str(e))

# MainWindow (with menu)
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.resize(1000,760)
        self.pdf_path = None
        self.worker = None
        self.page_count = None
        self._build_ui()

    def open_api_manager(self):
        dlg = ApiKeyManagerDialog(self)
        dlg.exec()

    def _build_ui(self):
        central = QWidget(); self.setCentralWidget(central)
        v = QVBoxLayout(central)
        v.addWidget(QLabel(f"Paste study text OR load a PDF."))
        h1 = QHBoxLayout()
        load_btn = QPushButton("Load PDF"); load_btn.clicked.connect(self.load_pdf); h1.addWidget(load_btn)
        self.page_input = QLineEdit(); self.page_input.setPlaceholderText("Pages (e.g. full OR 2-7,9)"); h1.addWidget(self.page_input)
        self.page_count_label = QLabel("")
        h1.addWidget(self.page_count_label)
        clear_btn = QPushButton("Clear PDF"); clear_btn.clicked.connect(self.clear_pdf); h1.addWidget(clear_btn)
        v.addLayout(h1)
        self.textbox = QPlainTextEdit(); self.textbox.setPlaceholderText("Paste text here (or load a searchable PDF)."); v.addWidget(self.textbox)
        ctrls = QHBoxLayout()
        ctrls.addWidget(QLabel("Total questions:"))
        self.qslider = QSlider(Qt.Horizontal); self.qslider.setMinimum(1); self.qslider.setMaximum(200); self.qslider.setValue(10)
        self.qspin = QSpinBox(); self.qspin.setRange(1,200); self.qspin.setValue(10)
        self.qslider.valueChanged.connect(self.qspin.setValue); self.qspin.valueChanged.connect(self.qslider.setValue)
        ctrls.addWidget(self.qslider); ctrls.addWidget(self.qspin)
        ctrls.addSpacing(12)
        ctrls.addWidget(QLabel("Time (min, 0 = no limit):"))
        self.tslider = QSlider(Qt.Horizontal); self.tslider.setMinimum(0); self.tslider.setMaximum(180); self.tslider.setValue(10)
        self.tspin = QSpinBox(); self.tspin.setRange(0,180); self.tspin.setValue(10)
        self.tslider.valueChanged.connect(self.tspin.setValue); self.tspin.valueChanged.connect(self.tslider.setValue)
        ctrls.addWidget(self.tslider); ctrls.addWidget(self.tspin)
        v.addLayout(ctrls)
        
        
# Bottom row with Generate, Status, and NEW API Settings Button
        h2 = QHBoxLayout()

# Generate button
        self.gen_btn = QPushButton("Generate Questions")
        self.gen_btn.setStyleSheet("background-color:#0b74de;color:white; padding:8px;")
        self.gen_btn.clicked.connect(self.on_generate)
        h2.addWidget(self.gen_btn)

# Status text
        self.status = QLabel("Ready")
        h2.addWidget(self.status)

# Spacer
        h2.addStretch()

# NEW — Visible API Settings Button
        self.api_btn = QPushButton("⚙ API Key Settings")
        self.api_btn.setStyleSheet(
        "background-color:#555;"
        "color:white;"
        "padding:6px;"
        "border-radius:4px;"
    )
        self.api_btn.clicked.connect(self.open_api_manager)
        h2.addWidget(self.api_btn)

        v.addLayout(h2)


    def load_pdf(self):
        path,_ = QFileDialog.getOpenFileName(self,"Open PDF","","PDF Files (*.pdf)")
        if not path: return
        self.pdf_path = path
        try:
            reader = PdfReader(path)
            self.page_count = len(reader.pages)
            self.page_count_label.setText(f"{self.page_count} pages")
            combined, pages_text = extract_text_from_pdf(path, None)
            if not combined or len(combined.strip()) < 50:
                self.textbox.setPlainText("")
                self.status.setText(f"Loaded PDF: {os.path.basename(path)} (searchable text not found; OCR silent fallback if needed).")
            else:
                self.textbox.setPlainText(combined[:200000])
                self.status.setText(f"Loaded PDF: {os.path.basename(path)} (searchable text loaded).")
        except Exception:
            self.textbox.setPlainText("")
            self.page_count = None
            self.page_count_label.setText("")
            self.status.setText(f"Loaded PDF: {os.path.basename(path)} (could not extract text).")

    def clear_pdf(self):
        self.pdf_path = None; self.textbox.clear(); self.status.setText("Cleared PDF/text."); self.page_count = None; self.page_count_label.setText("")

    def on_generate(self):
        text = self.textbox.toPlainText().strip()
        page_spec_raw = self.page_input.text().strip()
        page_ranges = parse_page_range(page_spec_raw) if page_spec_raw else None
        count = int(self.qspin.value()); time_min = int(self.tspin.value())
        if not text and not self.pdf_path:
            QMessageBox.warning(self,"Input needed","Paste study text or load a searchable PDF.")
            return
        combined_len = len(text) if text else 0
        safe_max = max(1, combined_len // MIN_CHARS_PER_QUESTION) if combined_len>0 else 0
        if safe_max and count > safe_max:
            res = QMessageBox.question(self,"Too many questions", f"Maximum reasonable questions based on text: {safe_max}. Reduce to {safe_max}?", QMessageBox.Yes|QMessageBox.No)
            if res == QMessageBox.Yes:
                count = safe_max; self.qspin.setValue(count)
            else:
                QMessageBox.information(self,"Add more text","Add more text or a searchable PDF to generate more questions.")
                return
        self.progress = QProgressDialog("", "Cancel", 0, 0, self)
        self.progress.setWindowModality(Qt.ApplicationModal); self.progress.setWindowTitle("Generating questions")
        self.progress.setAutoClose(False); self.progress.setAutoReset(False); self.progress.show()
        eta = estimate_eta_seconds(count)
        label = f"Generating {count} questions — ETA ~{eta//60}m {eta%60}s"
        self.progress.setLabelText(label)
        self.status.setText(label)
        self.gen_btn.setEnabled(False)
        self.worker = GenerationWorker(self.pdf_path, text, page_ranges, count, time_min)
        self.worker.progress.connect(lambda s: (self.progress.setLabelText(s), self.status.setText(s)))
        self.worker.finished.connect(self.on_finished)
        self.worker.start()

    def on_finished(self, status, payload):
        self.progress.close(); self.gen_btn.setEnabled(True)
        if status == "ocr_missing":
            QMessageBox.information(
                self,
                "OCR Not Installed",
                "This PDF appears to be scanned.\n\n"
                "To enable OCR text extraction, install Tesseract OCR:\n"
                "https://github.com/UB-Mannheim/tesseract/wiki\n\n"
                "Otherwise, paste text manually or use a searchable PDF."
            )
            self.status.setText("OCR not installed — scanned PDF requires OCR.")
            return

        # Handle invalid key: auto-delete + re-open dialog
        if status == "invalid_key":
            # remove stored key silently
            delete_config()
            QMessageBox.warning(
                self,
                "Invalid API Key",
                "Your Groq API key is invalid, expired, or revoked.\n\n"
                "It has been removed automatically.\n"
                "Please enter a new valid API key to continue."
            )
            dlg = GroqKeyDialog(self)
            if dlg.exec() == QDialog.Accepted:
                # reload config & env
                cfg = load_config()
                global GROQ_API_KEY
                GROQ_API_KEY = os.environ.get("GROQ_API_KEY", cfg.get("GROQ_API_KEY", "") or "")
                self.status.setText("API key replaced. Please run generation again.")
            else:
                self.status.setText("A valid API key is required. Operation cancelled.")
            return

        if status == "error":
            QMessageBox.critical(self,"Generation error", str(payload))
            self.status.setText("Generation failed.")
            return
        if status == "too_many":
            safe_max = payload.get("safe_max",1)
            QMessageBox.warning(self,"Too many requested", f"Maximum questions for provided text is: {safe_max}. Reduce request or add more text.")
            self.status.setText("Too many questions requested.")
            return
        if status == "ok":
            questions = payload.get("questions",[])
            time_min = payload.get("time_min",0)
            valid_count = payload.get("valid_count",0)
            ins_count = payload.get("insufficient_count",0)
            if ins_count >= max(1, math.floor(len(questions)*0.25)):
                QMessageBox.information(self, "Partial generation", f"Generation completed: {valid_count} valid, {ins_count} insufficient. Consider adding more text or a searchable PDF.")
            self.status.setText(f"Generated {len(questions)} questions ({valid_count} valid, {ins_count} insufficient).")
            if not questions:
                QMessageBox.critical(self,"No questions","Generation returned none.")
                return
            self.exam = ExamWindow(questions, time_min)
            self.exam.show()
            return
        QMessageBox.critical(self,"Unknown status", str(status)); self.status.setText("Unknown status.")

# Entry point
def main():
    global GROQ_API_KEY
    cfg = load_config()
    GROQ_API_KEY = os.environ.get("GROQ_API_KEY", cfg.get("GROQ_API_KEY", "") or "")

    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    # Prompt for key if missing
    if not GROQ_API_KEY or GROQ_API_KEY.strip() == "":
        dlg = GroqKeyDialog()
        res = dlg.exec()
        if res == QDialog.Accepted:
            cfg = load_config()
            GROQ_API_KEY = os.environ.get("GROQ_API_KEY", cfg.get("GROQ_API_KEY", "") or "")
        else:
            print("No API key provided — exiting.")
            return

    if not GROQ_API_KEY or GROQ_API_KEY.strip() == "":
        QMessageBox.critical(None, "No Groq API key", "No Groq API key configured. Exiting.")
        return

    w = MainWindow(); w.show()
    try:
        sys.exit(app.exec())
    except Exception as e:
        print("Application error:", e)

if __name__ == "__main__":
    print(f"{APP_TITLE} starting...")
    main()
