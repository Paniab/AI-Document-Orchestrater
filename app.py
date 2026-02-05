import os
import streamlit as st
import pdfplumber
import requests
import json
import re
import logging

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ---------------- CONFIG ----------------
st.set_page_config(page_title="AI Document Orchestrator", layout="centered")

# Read API key from Streamlit secrets or environment variable
_or_key_from_secrets = st.secrets.get("OPENROUTER_API_KEY")
_or_key_from_env = os.getenv("OPENROUTER_API_KEY", "")
# Normalize keys to avoid hidden whitespace issues
OPENROUTER_API_KEY = (_or_key_from_secrets or _or_key_from_env or "").strip()

_n8n_from_secrets = st.secrets.get("N8N_WEBHOOK_URL")
_n8n_from_env = os.getenv("N8N_WEBHOOK_URL", "")
N8N_WEBHOOK_URL = (_n8n_from_secrets or _n8n_from_env or "").strip()

OPENROUTER_KEY_SOURCE = "streamlit_secrets" if _or_key_from_secrets else ("env" if _or_key_from_env else "missing")
N8N_URL_SOURCE = "streamlit_secrets" if _n8n_from_secrets else ("env" if _n8n_from_env else "missing")

# Configuration constants
MAX_FILE_SIZE_MB: int = 10
MAX_QUESTION_LENGTH: int = 500
MAX_DOCUMENT_TOKENS: int = 30000  # Approximate token limit
MAX_TOKENS: int = 2000  # OpenRouter API max_tokens limit
REQUEST_TIMEOUT: int = 15
MIN_QUESTION_LENGTH: int = 3
OPENROUTER_API_URL: str = "https://openrouter.ai/api/v1/chat/completions"

if not OPENROUTER_API_KEY:
    st.error("OPENROUTER_API_KEY not found. Please set Streamlit secrets or environment variable.")
    st.stop()

if not N8N_WEBHOOK_URL or not N8N_WEBHOOK_URL.startswith("http"):
    st.error("N8N_WEBHOOK_URL not configured properly. Please check your secrets.")
    st.stop()

# ---------------- DIAGNOSTICS ----------------
with st.expander("Diagnostics", expanded=False):
    key_len = len(OPENROUTER_API_KEY)
    key_prefix = OPENROUTER_API_KEY[:6] + "..." if key_len >= 6 else "(too short)"
    st.write(f"OpenRouter key source: {OPENROUTER_KEY_SOURCE}")
    st.write(f"OpenRouter key length: {key_len}")
    st.write(f"OpenRouter key prefix: {key_prefix}")
    if not OPENROUTER_API_KEY.startswith("sk-or-"):
        st.warning("OpenRouter key does not look like an OpenRouter key (expected prefix: sk-or-).")
    if OPENROUTER_KEY_SOURCE == "missing":
        st.warning("OpenRouter key is missing. Check `.streamlit/secrets.toml` or environment variables.")
    if N8N_URL_SOURCE == "missing":
        st.warning("N8N webhook URL is missing. Check `.streamlit/secrets.toml` or environment variables.")
    # Warn if a root secrets.toml exists (Streamlit ignores it)
    if os.path.exists("secrets.toml") and OPENROUTER_KEY_SOURCE == "streamlit_secrets":
        st.warning("Found `secrets.toml` in project root. Streamlit ignores it; only `.streamlit/secrets.toml` is used.")
    if st.button("Test OpenRouter Auth"):
        try:
            headers = {
                "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                "Content-Type": "application/json",
                "HTTP-Referer": "http://localhost",
                "X-Title": "AI Document Orchestrator"
            }
            payload = {
                "model": "openai/gpt-4o",
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 5
            }
            test_resp = requests.post(
                OPENROUTER_API_URL,
                headers=headers,
                json=payload,
                timeout=REQUEST_TIMEOUT
            )
            st.write(f"Status: {test_resp.status_code}")
            st.write(f"Body (first 200 chars): {test_resp.text[:200]}")
        except Exception as e:
            st.error(f"Auth test failed: {e}")

# ---------------- VALIDATION FUNCTIONS ----------------
def validate_email(email: str) -> bool:
    """Validate email format using regex pattern.
    
    Args:
        email: Email address to validate
        
    Returns:
        True if email format is valid, False otherwise
    """
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(pattern, email) is not None

def validate_file_size(uploaded_file, max_size_mb: int = 10) -> bool:
    """Check if file size is within limits.
    
    Args:
        uploaded_file: Streamlit UploadedFile object
        max_size_mb: Maximum allowed file size in MB
        
    Returns:
        True if file is within size limit, False otherwise
    """
    if uploaded_file is None:
        return False
    size_mb = len(uploaded_file.getvalue()) / (1024 * 1024)
    return size_mb <= max_size_mb

def estimate_tokens(text: str) -> int:
    """Estimate token count for Gemini API (rough approximation).
    
    Args:
        text: Text to estimate tokens for
        
    Returns:
        Approximate token count
    """
    # Rough approximation: 1 token ≈ 4 characters
    return len(text) // 4

# ---------------- UI ----------------
st.title("AI-Powered Document Orchestrator")

uploaded_file = st.file_uploader("Upload PDF or TXT file", type=["pdf", "txt"])
question = st.text_input("Ask a question about the document", max_chars=MAX_QUESTION_LENGTH)

document_text = ""

# ---------------- Extract Text ----------------
if uploaded_file:
    if not validate_file_size(uploaded_file, max_size_mb=MAX_FILE_SIZE_MB):
        st.error(f"File size exceeds {MAX_FILE_SIZE_MB} MB limit.")
    else:
        try:
            if uploaded_file.type == "application/pdf":
                with pdfplumber.open(uploaded_file) as pdf:
                    for page in pdf.pages:
                        text = page.extract_text()
                        if text:
                            document_text += text + "\n"
            else:
                document_text = uploaded_file.read().decode("utf-8")

            st.success("Document uploaded successfully!")
            logger.info("Document uploaded successfully")  # No PII logging
        except Exception as e:
            st.error(f"Error reading document: {e}")
            logger.error(f"Document read error: {str(e)}")

# ---------------- Gemini Extraction ----------------
if st.button("Extract Structured Data"):
    if not document_text:
        st.warning("Please upload a file first.")
    elif not question:
        st.warning("Please enter a question.")
    elif len(question.strip()) < MIN_QUESTION_LENGTH:
        st.warning(f"Question must be at least {MIN_QUESTION_LENGTH} characters.")
    elif estimate_tokens(document_text) > MAX_DOCUMENT_TOKENS:
        st.error(f"Document is too large. Please upload a document with fewer tokens (current: {estimate_tokens(document_text)}, limit: {MAX_DOCUMENT_TOKENS})")
    else:
        prompt = f"""
Extract 5 to 8 important key-value pairs in JSON format from the document
based on the user's question.

Return ONLY valid JSON.

Document:
{document_text}

Question:
{question}
"""

        with st.spinner("Extracting data with AI..."):
            try:
                headers = {
                    "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "http://localhost",
                    "X-Title": "AI Document Orchestrator"
                }
                
                payload = {
                    "model": "openai/gpt-4o",
                    "messages": [
                        {"role": "user", "content": prompt}
                    ],
                    "temperature": 0.7,
                    "max_tokens": MAX_TOKENS
                }
                
                response = requests.post(
                    OPENROUTER_API_URL,
                    headers=headers,
                    json=payload,
                    timeout=REQUEST_TIMEOUT
                )
                response.raise_for_status()
                
                api_response = response.json()
                raw_text = api_response["choices"][0]["message"]["content"].strip()
                
                # Clean markdown code blocks
                if raw_text.startswith("```"):
                    raw_text = raw_text.strip("`")
                    if raw_text.lower().startswith("json"):
                        raw_text = raw_text[4:].strip()
                
                structured_data = json.loads(raw_text)
                logger.info("Successfully extracted structured data")
                
            except json.JSONDecodeError as e:
                st.error(f"Failed to parse AI response as JSON: {str(e)}")
                logger.error(f"JSON decode error: {str(e)}")
                structured_data = None
            except requests.exceptions.HTTPError as e:
                st.error(f"OpenRouter API error: {e.response.status_code} - {e.response.text}")
                logger.error(f"OpenRouter API error: {str(e)}")
                structured_data = None
            except Exception as e:
                st.error(f"AI processing error: {str(e)}")
                logger.error(f"AI processing error: {str(e)}")
                structured_data = None

        if structured_data:
            st.subheader("Structured Data Extracted")
            st.json(structured_data)
            
            st.session_state["structured_data"] = structured_data
            st.session_state["document_text"] = document_text
            st.session_state["question"] = question

# ---------------- Email Automation ----------------
if st.session_state.get("structured_data"):
    recipient_email = st.text_input("Recipient Email ID")

    if st.button("Send Alert Mail"):
        if not recipient_email:
            st.warning("Please enter a recipient email.")
        elif not validate_email(recipient_email):
            st.error("Invalid email format. Please enter a valid email address.")
        else:
            payload = {
                "document_text": st.session_state["document_text"],
                "question": st.session_state["question"],
                "structured_data": st.session_state["structured_data"],
                "recipient_email": recipient_email
            }

            with st.spinner("Sending email via N8N workflow..."):
                try:
                    response = requests.post(N8N_WEBHOOK_URL, json=payload, timeout=REQUEST_TIMEOUT)
                    logger.info(f"N8N webhook called successfully: {response.status_code}")
                    
                    # Since N8N returns 200 but empty body, generate response from our data
                    if response.status_code == 200:
                        # Extract a summary from the structured data
                        summary_text = "Summary of extracted data:\n"
                        for key, value in st.session_state["structured_data"].items():
                            summary_text += f"• {key}: {value}\n"
                        
                        result = {
                            "final_answer": summary_text,
                            "email_body": f"Document Analysis Report\n\n{summary_text}\n\nQuestion asked: {st.session_state['question']}",
                            "status": "Email successfully sent via N8N"
                        }
                        st.success("✅ Email sent successfully!")
                    else:
                        result = {
                            "final_answer": "N8N workflow completed",
                            "email_body": "Email processing initiated",
                            "status": f"HTTP {response.status_code}"
                        }
                        
                except requests.exceptions.Timeout:
                    result = {
                        "final_answer": "Request timed out",
                        "email_body": "No email sent",
                        "status": f"Failed: Request timeout after {REQUEST_TIMEOUT} seconds"
                    }
                    logger.error("N8N webhook timeout")
                    st.error("Request timed out. Please try again.")
                except Exception as e:
                    result = {
                        "final_answer": "Webhook error",
                        "email_body": "No email sent",
                        "status": f"Failed: {str(e)}"
                    }
                    logger.error(f"N8N webhook error: {str(e)}")
                    st.error(f"Error sending email: {str(e)}")

            st.subheader("Final Analytical Answer")
            final_answer = result.get("final_answer", "No answer available")
            st.write(final_answer if final_answer else "No answer available")

            st.subheader("Generated Email Body")
            email_body = result.get("email_body", "No email body available")
            st.write(email_body if email_body else "No email body available")

            st.subheader("Email Automation Status")
            status = result.get("status", "Unknown status")
            st.write(status if status else "Unknown status")
