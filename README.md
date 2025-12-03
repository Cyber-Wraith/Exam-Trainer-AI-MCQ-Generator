# CyberWraith: Exam Trainer (AI MCQ Generator)

An AI-powered Exam Trainer built by **Cyber Wraith**.  
The app generates high-quality, strictly-formatted MCQs (A–D) directly from PDFs or pasted text using Groq LLMs.

---

## 🚀 Features

- Generate professional exam-style MCQs (A–D only)
- Strict format enforcement (no True/False, no multi-select)
- PDF text extraction with automatic OCR fallback
- Smart page-reference detection (shows which page each question came from)
- Real-time exam mode with timer
- Full review mode with color-coded answers
- Export results to **TXT** and **PDF**
- Secure: **API key stored locally only**, never uploaded
- Built with PySide6, Groq Llama 3, ReportLab, RapidFuzz

---

## 🔑 API Key Required (User must create their own)

To run the app, you need to supply your own **Groq API key**.

### How to get one:

1. Go to: https://console.groq.com/
2. Create a free account or sign in
3. Open the **API Keys** tab
4. Click **Create API Key**
5. Copy the key and paste it in the app when prompted

Your key is stored **only on your computer** in:

- Windows: `%APPDATA%\ExamTrainer\config.json`
- macOS: `~/Library/Application Support/ExamTrainer/config.json`
- Linux: `~/.config/ExamTrainer/config.json`

---

## 🛠 If you want OCR (for scanned PDFs)

Install Tesseract OCR:

Windows (recommended build):  
https://github.com/UB-Mannheim/tesseract/wiki

After installation, the app will automatically detect it.

---

## 📦 Building the .exe (Developer Only)

