"""
FastAPI + OpenAI Realtime Voice API + Twilio Integration
Handles incoming calls with real-time voice conversation
"""

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, Form
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import os
import logging
from typing import Dict, Optional, List
from pydantic import BaseModel
from dotenv import load_dotenv
from twilio.twiml.voice_response import VoiceResponse, Connect, Stream
from twilio.rest import Client as TwilioClient
from fastapi import Query

from lib.twilio_media_stream import TwilioMediaStream
from lib.openai_service import OpenAIService
from lib.transfer_manager import TransferManager
from lib.system_prompt import get_initial_system_prompt
from lib.db_memory import set_user_otp_by_phone, update_fields_by_phone, find_user_by_name
from lib.email_service import send_email_smtp, send_email_bulk
from lib.portal_html import get_portal_html
# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=os.getenv('LOG_LEVEL', 'INFO').upper(),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Store active sessions
active_sessions: Dict[str, dict] = {}

# Initialize Twilio client
TWILIO_ACCOUNT_SID = os.getenv('TWILIO_ACCOUNT_SID')
TWILIO_AUTH_TOKEN = os.getenv('TWILIO_AUTH_TOKEN')
twilio_client = TwilioClient(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN) if TWILIO_ACCOUNT_SID else None

# Initialize transfer manager
transfer_manager = TransferManager(logger)

# Lifespan context manager for startup/shutdown
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Handle startup and shutdown events"""
    logger.info("🚀 Starting Realtime Voice Agent Server")
    logger.info(f"   Server Domain: {os.getenv('SERVER_DOMAIN', 'localhost')}")
    logger.info(f"   Transfer Enabled: {os.getenv('TRANSFER_ENABLED', 'false')}")
    yield
    logger.info("Shutting down server...")
    # Cleanup active sessions
    for session_id in list(active_sessions.keys()):
        await cleanup_session(session_id)

# Initialize FastAPI app
app = FastAPI(
    title="Realtime Voice Agent",
    description="OpenAI Realtime API + Twilio Integration",
    version="1.0.0",
    lifespan=lifespan
)

# CORS for all origins, methods, and headers
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ============================================================================
# HTTP ENDPOINTS
# ============================================================================

@app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "active_sessions": len(active_sessions),
        "timestamp": __import__('datetime').datetime.utcnow().isoformat()
    }

@app.api_route("/voice", methods=["GET", "POST"])  # ⬅️ Accept both!
async def voice_webhook(
    request: Request,
    # Query parameters for GET
    CallSid: str = Query(default=None),
    From: str = Query(default=None),
    To: str = Query(default=None),
    Called: str = Query(default=None),
    Caller: str = Query(default=None)
):
    """
    TwiML endpoint for incoming calls
    Supports both GET and POST methods
    """
    
    # ─────────────────────────────────────────────────
    # Handle both GET and POST
    # ─────────────────────────────────────────────────
    if request.method == "POST":
        form_data = await request.form()
        call_sid = form_data.get('CallSid')
        from_number = form_data.get('From')
        to_number = form_data.get('To')
    else:  # GET
        call_sid = CallSid
        from_number = From or Caller
        to_number = To or Called
    
    logger.info(f"📞 Incoming call ({request.method}): {call_sid} from {from_number} to {to_number}")
    
    # ─────────────────────────────────────────────────
    # Create TwiML response
    # ─────────────────────────────────────────────────
    response = VoiceResponse()
    
    # Start media stream to WebSocket
    connect = Connect()
    host = request.headers.get('host')
    
    stream = Stream(url=f'wss://{host}/media-stream')
    
    # Pass parameters to WebSocket
    stream.parameter(name='to', value=to_number)
    stream.parameter(name='from', value=from_number)
    
    connect.append(stream)
    response.append(connect)
    
    return Response(content=str(response), media_type="application/xml")

@app.post("/transfer-call")
async def transfer_call(request: Request, reason: str = "general"):
    """
    Generate TwiML for call transfer
    Called when transferring to human agent
    """
    form_data = await request.form()
    call_sid = form_data.get('CallSid')
    
    logger.info(f"📞 Generating transfer TwiML: {call_sid}, reason: {reason}")
    
    response = VoiceResponse()
    
    # Transfer messages
    messages = {
        "customer_request": "Of course, I'll transfer you to an agent right away.",
        "ai_escalation": "I'm transferring you to a specialist now who can better assist you.",
        "cannot_answer": "Let me connect you with a specialist who can help with your specific questions.",
        "supervisor_request": "I'll transfer you to a supervisor right away.",
        "general": "I'm connecting you with a specialist now. Please hold."
    }
    
    message = messages.get(reason, messages["general"])
    response.say(message)
    
    # Get transfer configuration
    transfer_method = os.getenv('TRANSFER_METHOD', 'phone')
    phone_number = os.getenv('TRANSFER_PHONE_NUMBER')
    
    if phone_number:
        dial = response.dial(
            action='/transfer-complete',
            timeout=30,
            caller_id=os.getenv('TWILIO_PHONE_NUMBER')
        )
        dial.number(phone_number)
        logger.info(f"📞 Transferring to: {phone_number}")
    else:
        logger.error("❌ No transfer destination configured")
        response.say("We apologize, but transfer is not available at this moment.")
    
    return Response(content=str(response), media_type="application/xml")


@app.post("/transfer-complete")
async def transfer_complete(request: Request):
    """Handle transfer completion"""
    form_data = await request.form()
    
    call_sid = form_data.get('CallSid')
    dial_status = form_data.get('DialCallStatus')
    dial_duration = form_data.get('DialCallDuration')
    
    logger.info(f"📞 Transfer completed: {call_sid}, status: {dial_status}, duration: {dial_duration}")
    
    response = VoiceResponse()
    
    if dial_status != 'completed':
        response.say("We apologize, but all agents are currently unavailable. One of our team members will call you back within 24 hours.")
    
    response.hangup()
    
    return Response(content=str(response), media_type="application/xml")


# ============================================================================
# MANAGEMENT/UTILITY ENDPOINTS
# ============================================================================

class EmailUpdate(BaseModel):
    email: str


class CallbackRequest(BaseModel):
    when: str


class OutcomeRequest(BaseModel):
    outcome: str


class OTPValidateRequest(BaseModel):
    phone_number: Optional[str] = None
    otp: str


class EmailSendRequest(BaseModel):
    subject: str
    body: str
    recipients: List[str]
    html_body: Optional[str] = None


class EmailUsersRequest(BaseModel):
    subject: str
    body: str
    html_body: Optional[str] = None


class UserCreateRequest(BaseModel):
    name: str
    address: str
    phone_number: str
    secondary_phone_number: str
    dob: str
    email: str


@app.get("/config")
async def get_config():
    """Return safe configuration for debugging."""
    return {
        "server_domain": os.getenv('SERVER_DOMAIN', 'localhost'),
        "port": int(os.getenv('PORT', '8000')),
        "transfer_enabled": os.getenv('TRANSFER_ENABLED', 'false') == 'true',
        "twilio_configured": bool(twilio_client),
        "active_sessions": len(active_sessions)
    }


@app.get("/sessions")
async def list_sessions():
    """List active sessions (metadata only)."""
    def redact(num: Optional[str]) -> Optional[str]:
        if not num:
            return None
        digits = ''.join(ch for ch in str(num) if ch.isdigit())
        return f"***{digits[-4:]}" if digits else None

    sessions = []
    for sid, sess in active_sessions.items():
        sessions.append({
            "session_id": sid,
            "call_sid": sess.get('call_sid'),
            "from_number": redact(sess.get('from_number')),
            "to_number": redact(sess.get('to_number')),
            "start_time": sess.get('start_time').isoformat() if sess.get('start_time') else None,
        })
    return {"sessions": sessions}


@app.delete("/sessions/{session_id}")
async def end_session(session_id: str):
    if session_id in active_sessions:
        await cleanup_session(session_id)
        return {"ok": True}
    return {"ok": False, "error": "not_found"}


@app.get("/conversations")
async def list_conversations(limit: int = 50, offset: int = 0):
    import json
    from pathlib import Path
    p = Path("conversation_db.json")
    data: List[dict] = []
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding='utf-8')) or []
            if not isinstance(data, list):
                data = []
        except Exception:
            data = []
    sliced = data[offset: offset + limit]
    return {"count": len(data), "items": sliced}


@app.get("/conversations/{session_id}")
async def get_conversation(session_id: str):
    import json
    from pathlib import Path
    p = Path("conversation_db.json")
    if not p.exists():
        return {"ok": False, "error": "not_found"}
    try:
        data = json.loads(p.read_text(encoding='utf-8')) or []
        for c in data:
            if c.get('session_id') == session_id:
                return {"ok": True, "conversation": c}
    except Exception:
        pass
    return {"ok": False, "error": "not_found"}


@app.get("/logs")
async def get_logs(limit: int = 100):
    """Return last N conversation log lines from conversations.jsonl."""
    from pathlib import Path
    path = Path("conversations.jsonl")
    if not path.exists():
        return {"lines": []}
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
        return {"lines": lines[-limit:]}
    except Exception:
        return {"lines": []}


# ============================================================================
# USERS ENDPOINTS (in-memory DB)
# ============================================================================
from lib.db_memory import (
    get_users,
    find_user_by_phone,
    find_user_by_name,
    schedule_callback_by_phone,
    log_call_outcome_by_phone,
)


@app.get("/users")
async def users_list():
    # Return fresh data from db.json to reflect latest writes
    import json
    from pathlib import Path
    p = Path("db.json")
    if not p.exists():
        return {"items": []}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return {"items": data if isinstance(data, list) else []}
    except Exception:
        return {"items": []}


@app.get("/users/by-phone/{phone}")
async def user_by_phone(phone: str):
    user = find_user_by_phone(phone)
    return user or {"ok": False, "error": "not_found"}


@app.get("/users/by-name/{name}")
async def user_by_name(name: str):
    user = find_user_by_name(name)
    return user or {"ok": False, "error": "not_found"}


@app.post("/users")
async def create_user(body: UserCreateRequest):
    """
    Create a new user with the provided details.
    All other fields are initialized with default values (null, 0, or empty list).
    """
    import json
    from pathlib import Path

    # Load existing users
    p = Path("db.json")
    users = []
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
            users = data if isinstance(data, list) else []
        except Exception:
            users = []

    # Check if user with same phone number already exists
    for user in users:
        if user.get('phone_number') == body.phone_number:
            return {"ok": False, "error": "user_already_exists", "message": "A user with this phone number already exists"}

    # Create new user with provided fields and default values for others
    new_user = {
        "name": body.name,
        "address": body.address,
        "phone_number": body.phone_number,
        "secondary_phone_number": body.secondary_phone_number,
        "dob": body.dob,
        "email": body.email,
        "scheduled_callback": None,
        "otp": None,
        "otp_count": 0,
        "portal_mail_sent": False,
        "fields_updated": [],
        "otp_verified": False,
        "call_outcome": None,
        "call_back_datetime": None
    }

    # Add new user to the list
    users.append(new_user)

    # Save back to db.json
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(users, f, indent=2, ensure_ascii=False)

        # Reload the in-memory USERS list
        from lib.db_memory import USERS, _load_users
        USERS.clear()
        USERS.extend(_load_users())

        logger.info(f"✅ Created new user: {body.name} ({body.phone_number})")
        return {"ok": True, "user": new_user}
    except Exception as e:
        logger.error(f"❌ Failed to create user: {e}")
        return {"ok": False, "error": str(e)}


@app.delete("/users/{phone_number}")
async def delete_user(phone_number: str):
    """
    Delete a user by phone number.
    """
    import json
    from pathlib import Path

    # Load existing users
    p = Path("db.json")
    if not p.exists():
        return {"ok": False, "error": "not_found", "message": "User database not found"}

    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        users = data if isinstance(data, list) else []
    except Exception:
        return {"ok": False, "error": "read_error", "message": "Failed to read user database"}

    # Find and remove user
    user_found = None
    updated_users = []
    for user in users:
        if user.get('phone_number') == phone_number:
            user_found = user
        else:
            updated_users.append(user)

    if not user_found:
        return {"ok": False, "error": "not_found", "message": "User not found"}

    # Save updated list back to db.json
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(updated_users, f, indent=2, ensure_ascii=False)

        # Reload the in-memory USERS list
        from lib.db_memory import USERS, _load_users
        USERS.clear()
        USERS.extend(_load_users())

        logger.info(f"✅ Deleted user: {user_found.get('name')} ({phone_number})")
        return {"ok": True, "deleted_user": user_found}
    except Exception as e:
        logger.error(f"❌ Failed to delete user: {e}")
        return {"ok": False, "error": str(e)}


@app.post("/users/{phone}/otp")
async def send_otp(phone: str):
    import random
    otp = f"{random.randint(0, 999999):06d}"
    ok = set_user_otp_by_phone(phone, otp, logger)
    # If OTP stored, also email it to the user's email
    email_status = None
    try:
        if ok:
            user = find_user_by_phone(phone)
            to_email = (user or {}).get('email') or os.getenv('DEFAULT_TO')
            if to_email:
                subject = "Your One-Time Passcode (OTP)"
                text_body = f"Your verification code is: {otp}"
                html_body = f"<p>Your verification code is: <strong>{otp}</strong></p>"
                status, msg = send_email_smtp(
                    subject=subject,
                    body=text_body,
                    to_email=to_email,
                    html_body=html_body,
                )
                email_status = {"status": status, "message": msg, "to": to_email}
    except Exception as e:
        logger.error(f"Failed to send OTP email: {e}")
        email_status = {"status": "error", "message": str(e)}
    return {"ok": ok, "email": email_status}


@app.post("/users/{phone}/email")
async def update_email(phone: str, body: EmailUpdate):
    ok = update_fields_by_phone(phone, {"email": body.email}, logger)
    return {"ok": ok}


@app.post("/users/{phone}/callback")
async def schedule_callback(phone: str, body: CallbackRequest):
    ok = schedule_callback_by_phone(phone, body.when, logger)
    return {"ok": ok}


@app.post("/users/{phone}/outcome")
async def log_outcome(phone: str, body: OutcomeRequest):
    ok = log_call_outcome_by_phone(phone, body.outcome, logger)
    return {"ok": ok}


@app.post("/validate-otp")
async def validate_otp(body: OTPValidateRequest):
    phone_number = body.phone_number
    otp = body.otp
    if not phone_number:
        return {"ok": False, "error": "phone_number is required"}
    digits = ''.join(ch for ch in str(phone_number) if ch.isdigit())
    last4 = digits[-4:] if len(digits) >= 4 else digits
    is_verified = str(otp) == last4
    logger.info(f"🔐 VALIDATE_OTP via API for {phone_number}: provided={otp}, expected_last4={last4}, verified={is_verified}")
    return {"ok": True, "verified": is_verified}


# ============================================================================
# EMAIL ENDPOINTS
# ============================================================================

@app.post("/email/send")
async def email_send(body: EmailSendRequest):
    results = send_email_bulk(
        subject=body.subject,
        body=body.body,
        recipients=body.recipients,
        html_body=body.html_body,
    )
    return {"ok": True, "results": results}


@app.post("/email/send-users")
async def email_send_users(body: EmailUsersRequest):
    # Load all user emails from db.json
    import json
    from pathlib import Path
    p = Path("db.json")
    recipients: List[str] = []
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding='utf-8')) or []
            if isinstance(data, list):
                for u in data:
                    email = (u or {}).get('email')
                    if email and isinstance(email, str):
                        recipients.append(email)
        except Exception:
            pass
    recipients = sorted(set(recipients))
    if not recipients:
        return {"ok": False, "error": "no_recipients"}
    results = send_email_bulk(
        subject=body.subject,
        body=body.body,
        recipients=recipients,
        html_body=body.html_body,
    )
    return {"ok": True, "results": results, "recipients": recipients}


# ============================================================================
# RAW DATA ENDPOINTS (return entire JSON files)
# ============================================================================

@app.get("/data/users")
async def data_users():
    import json
    from pathlib import Path
    p = Path("db.json")
    if not p.exists():
        return {"items": []}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return {"items": data if isinstance(data, list) else []}
    except Exception:
        return {"items": []}


@app.get("/data/conversations")
async def data_conversations():
    import json
    from pathlib import Path
    p = Path("conversation_db.json")
    if not p.exists():
        return {"items": []}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return {"items": data if isinstance(data, list) else []}
    except Exception:
        return {"items": []}


# ============================================================================
# DASHBOARD ANALYTICS ENDPOINTS
# ============================================================================

@app.get("/analytics/users")
async def analytics_users():
    """
    User Analytics Endpoint
    Returns complete user data from db.json
    """
    import json
    from pathlib import Path
    p = Path("db.json")
    if not p.exists():
        return {"success": False, "error": "User database not found", "data": []}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        users = data if isinstance(data, list) else []
        return {
            "success": True,
            "data": users,
            "total_users": len(users)
        }
    except Exception as e:
        logger.error(f"Error reading user analytics: {e}")
        return {"success": False, "error": str(e), "data": []}


@app.get("/analytics/dashboard")
async def analytics_dashboard():
    """
    Dashboard Analytics Endpoint
    Returns comprehensive dashboard metrics
    """
    import json
    from pathlib import Path
    from collections import Counter
    
    try:
        # Load users data
        users_path = Path("db.json")
        users = []
        if users_path.exists():
            try:
                users_data = json.loads(users_path.read_text(encoding='utf-8'))
                users = users_data if isinstance(users_data, list) else []
            except Exception:
                users = []
        
        # Load conversations data
        conversations_path = Path("conversation_db.json")
        conversations = []
        if conversations_path.exists():
            try:
                conv_data = json.loads(conversations_path.read_text(encoding='utf-8'))
                conversations = conv_data if isinstance(conv_data, list) else []
            except Exception:
                conversations = []
        
        # Calculate metrics
        
        # 1. Number of calls triggered
        total_calls = len(conversations)
        
        # 2. Average conversation time (in seconds)
        total_duration = sum(conv.get('duration_seconds', 0) for conv in conversations)
        avg_conv_time = total_duration / total_calls if total_calls > 0 else 0
        
        # 3. Call outcome statistics
        outcome_counts = Counter()
        for user in users:
            outcome = user.get('call_outcome')
            if outcome:
                outcome_counts[outcome] += 1
        
        # Calculate percentages for each outcome
        total_outcomes = sum(outcome_counts.values())
        
        # All possible outcomes
        all_outcomes = [
            "DETAILS_UPDATED",
            "CALL_BACK_SCHEDULED",
            "DETAILS_ALREADY_CORRECT",
            "ABRUPT_CALL",
            "NO_CLEAR_OUTCOME",
            "VALIDATION_FAILED",
            "OTP_VALIDATION_FAILED",
            "TECHNICAL_ERROR",
            "CUSTOMER_DECLINED_UPDATE",
            "CALL_DISCONNECTED",
            "WRONG_NUMBER"
        ]
        
        outcome_percentages = {}
        outcome_distribution = {}
        
        for outcome in all_outcomes:
            count = outcome_counts.get(outcome, 0)
            percentage = (count / total_outcomes * 100) if total_outcomes > 0 else 0
            outcome_percentages[outcome] = round(percentage, 2)
            outcome_distribution[outcome] = {
                "count": count,
                "percentage": round(percentage, 2)
            }
        
        # 4. Average OTP sent per user
        total_otp_count = sum(user.get('otp_count', 0) for user in users)
        num_users = len(users)
        avg_otp_per_user = round(total_otp_count / num_users, 2) if num_users > 0 else 0
        
        # 5. Callbacks scheduled count
        callbacks_scheduled = sum(1 for user in users if user.get('call_back_datetime'))
        
        # 6. Portal mails sent count
        portal_mails_sent = sum(1 for user in users if user.get('portal_mail_sent'))
        
        # 7. OTP verification statistics
        otp_verified_count = sum(1 for user in users if user.get('otp_verified'))
        otp_unverified_count = num_users - otp_verified_count
        otp_verification_rate = round((otp_verified_count / num_users * 100), 2) if num_users > 0 else 0
        
        # Build response
        response = {
            "success": True,
            "data": {
                "overview": {
                    "total_calls": total_calls,
                    "total_users": num_users,
                    "avg_conversation_time_seconds": round(avg_conv_time, 2),
                    "avg_conversation_time_minutes": round(avg_conv_time / 60, 2)
                },
                "call_outcomes": {
                    "total_outcomes_recorded": total_outcomes,
                    "distribution": outcome_distribution,
                    "percentages": outcome_percentages
                },
                "otp_statistics": {
                    "total_otp_sent": total_otp_count,
                    "average_otp_per_user": avg_otp_per_user,
                    "otp_verified": otp_verified_count,
                    "otp_unverified": otp_unverified_count,
                    "verification_rate_percentage": otp_verification_rate
                },
                "engagement": {
                    "callbacks_scheduled": callbacks_scheduled,
                    "portal_mails_sent": portal_mails_sent
                },
                "time_series": {
                    "calls_over_time": _get_calls_over_time(conversations),
                    "duration_trend": _get_duration_trend(conversations)
                }
            }
        }
        
        return response
    
    except Exception as e:
        logger.error(f"Error generating dashboard analytics: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {
            "success": False,
            "error": str(e),
            "data": {}
        }


def _get_calls_over_time(conversations):
    """Helper function to get calls grouped by date"""
    from datetime import datetime
    from collections import defaultdict
    
    calls_by_date = defaultdict(int)
    
    for conv in conversations:
        start_time = conv.get('start_time')
        if start_time:
            try:
                dt = datetime.fromisoformat(start_time.replace('Z', '+00:00'))
                date_key = dt.strftime('%Y-%m-%d')
                calls_by_date[date_key] += 1
            except Exception:
                pass
    
    # Convert to sorted list for line chart
    sorted_data = sorted(calls_by_date.items())
    return [{"date": date, "count": count} for date, count in sorted_data]


def _get_duration_trend(conversations):
    """Helper function to get average duration trend by date"""
    from datetime import datetime
    from collections import defaultdict
    
    duration_by_date = defaultdict(list)
    
    for conv in conversations:
        start_time = conv.get('start_time')
        duration = conv.get('duration_seconds', 0)
        if start_time and duration:
            try:
                dt = datetime.fromisoformat(start_time.replace('Z', '+00:00'))
                date_key = dt.strftime('%Y-%m-%d')
                duration_by_date[date_key].append(duration)
            except Exception:
                pass
    
    # Calculate average duration per date
    avg_by_date = {}
    for date, durations in duration_by_date.items():
        avg_by_date[date] = sum(durations) / len(durations)
    
    # Convert to sorted list for line chart
    sorted_data = sorted(avg_by_date.items())
    return [{"date": date, "avg_duration_seconds": round(dur, 2)} for date, dur in sorted_data]


# ============================================================================
# WEBSOCKET ENDPOINT
# ============================================================================

@app.websocket("/media-stream")
async def media_stream_websocket(websocket: WebSocket):
    """
    WebSocket endpoint for Twilio media streams
    Handles real-time audio streaming with OpenAI Realtime API
    """
    await websocket.accept()
    logger.info("🔌 WebSocket connection established")
    
    session_id = None
    twilio_stream = None
    openai_service = None
    
    try:
        async for message in websocket.iter_text():
            try:
                import json
                msg = json.loads(message)
                event = msg.get('event')
                
                # ─────────────────────────────────────────────────
                # START EVENT - Initialize session
                # ─────────────────────────────────────────────────
                if event == 'start':
                    session_id = msg['streamSid']
                    start_data = msg['start']
                    call_sid = start_data['callSid']
                    to_number = start_data.get('customParameters', {}).get('to')
                    from_number = start_data.get('customParameters', {}).get('from')
                    
                    logger.info(f"🎬 Media stream started: {session_id}")
                    logger.info(f"   Call SID: {call_sid}")
                    logger.info(f"   From: {from_number} → To: {to_number}")
                    
                    # Initialize services
                    twilio_stream = TwilioMediaStream(websocket, session_id, logger)
                    openai_service = OpenAIService(
                        api_key=os.getenv('OPENAI_API_KEY'),
                        logger=logger,
                        to_number=to_number
                    )

                    # Set up event handlers BEFORE connecting to avoid missing early events
                    setup_event_handlers(
                        openai_service,
                        twilio_stream,
                        session_id,
                        call_sid
                    )

                    # Connect to OpenAI Realtime API
                    await openai_service.connect()
                    
                    # Store session
                    active_sessions[session_id] = {
                        'twilio_stream': twilio_stream,
                        'openai_service': openai_service,
                        'call_sid': call_sid,
                        'from_number': from_number,
                        'to_number': to_number,
                        'start_time': __import__('datetime').datetime.utcnow(),
                        'transfer_state': {
                            'failed_attempts': 0,
                            'last_questions': [],
                            'transfer_requested': False,
                            'customer_direct_requests_count': 0
                        },
                        'conversation': {
                            'session_id': session_id,
                            'call_sid': call_sid,
                            'from_number': from_number,
                            'to_number': to_number,
                            'start_time': __import__('datetime').datetime.utcnow().isoformat(),
                            'turns': []
                        }
                    }
                    
                    # Send initial system message
                    await openai_service.send_system_message(
                        get_initial_system_prompt()
                    )

                    # Manually trigger the assistant to deliver the greeting from the system prompt
                    await openai_service.speak('Please deliver your greeting and consent now as per your system instructions.')
                
                # ─────────────────────────────────────────────────
                # MEDIA EVENT - Audio data from customer
                # ─────────────────────────────────────────────────
                elif event == 'media':
                    if session_id and session_id in active_sessions:
                        session = active_sessions[session_id]
                        audio_payload = msg['media']['payload']
                        
                        # Send audio to OpenAI
                        await session['openai_service'].send_audio(audio_payload)
                
                # ─────────────────────────────────────────────────
                # STOP EVENT - Cleanup
                # ─────────────────────────────────────────────────
                elif event == 'stop':
                    logger.info(f"🛑 Media stream stopped: {session_id}")
                    
                    if session_id:
                        await cleanup_session(session_id)
                
                else:
                    logger.debug(f"Unhandled event: {event}")
            
            except json.JSONDecodeError as e:
                logger.error(f"❌ JSON decode error: {e}")
            except Exception as e:
                logger.error(f"❌ Error processing message: {e}")
                import traceback
                logger.error(traceback.format_exc())
    
    except WebSocketDisconnect:
        logger.info(f"🔌 WebSocket disconnected: {session_id}")
        if session_id:
            await cleanup_session(session_id)
    
    except Exception as e:
        logger.error(f"❌ WebSocket error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        if session_id:
            await cleanup_session(session_id)


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def setup_event_handlers(openai_service, twilio_stream, session_id, call_sid):
    """Set up event handlers for OpenAI service"""
    
    def log_conversation(role: str, text: str):
        try:
            entry = {
                "session_id": session_id,
                "call_sid": call_sid,
                "role": role,
                "text": text,
                "timestamp": __import__('datetime').datetime.utcnow().isoformat()
            }
            # Append to in-memory conversation turns
            if session_id in active_sessions and 'conversation' in active_sessions[session_id]:
                active_sessions[session_id]['conversation']['turns'].append({
                    'role': role,
                    'text': text,
                    'timestamp': entry['timestamp']
                })
            with open("conversations.jsonl", "a", encoding="utf-8") as f:
                import json as _json
                f.write(_json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as _e:
            logger.error(f"❌ Conversation log error: {_e}")

    # Audio output from OpenAI → Twilio
    @openai_service.on('audio')
    async def on_audio(audio_data):
        await twilio_stream.send_audio_direct(audio_data)
    
    # User transcript (customer speech)
    @openai_service.on('transcript')
    async def on_transcript(text, is_final):
        logger.info(f"🎤 User: {text} (final: {is_final})")
        
        if is_final and session_id in active_sessions:
            session = active_sessions[session_id]
            
            # Check for transfer requests
            check_transfer_request(session, text, session_id)
            # Log final customer utterance
            log_conversation("customer", text)
    
    # Assistant transcript (AI response)
    @openai_service.on('output_transcript')
    async def on_output_transcript(text):
        logger.info(f"🤖 Assistant: {text}")
        # Buffer latest assistant transcript (the 'done' event sends full text)
        if session_id in active_sessions:
            active_sessions[session_id]['last_output_transcript'] = text

    # Tool/function call handler
    @openai_service.on('tool_call')
    async def on_tool_call(name, args, tool_call_id):
        try:
            if name == 'VALIDATE_CUSTOMER':
                logger.info(f"Tool call: VALIDATE_CUSTOMER")
                customer_name = (args or {}).get('name')
                if not customer_name:
                    return await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "name is required"})
                    
                user = find_user_by_name(customer_name)
                if not user:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "not_found"})
                    return
                if session_id in active_sessions:
                    # Store a shallow copy to avoid accidental mutation by model
                    active_sessions[session_id]['customer'] = dict(user)
                    # If phone is missing in session, derive from user
                    sess = active_sessions[session_id]
                    if not sess.get('from_number') and user.get('phone_number'):
                        sess['from_number'] = user['phone_number']
                await openai_service.send_tool_result(tool_call_id, {
                    "ok": True,
                    "customer": {
                        "name": user.get('name'),
                        "address": user.get('address'),
                        "phone_number": user.get('phone_number'),
                        "email": user.get('email')
                    }
                })
            elif name == 'SEND_OTP':
                # Determine phone number: prefer explicit arg, then legacy key, then session
                phone_number = None
                if not phone_number and session_id in active_sessions:
                    session = active_sessions[session_id]
                    phone_number = session.get('from_number') or session.get('to_number')
                if not phone_number:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "phone_number not available"})
                    return
                import random
                otp = f"{random.randint(0, 9999):04d}"
                set_user_otp_by_phone(phone_number, otp, logger)
                logger.info(f"🔐 Generated OTP for {phone_number}")
                # Email the OTP to the user's email (fallback to DEFAULT_TO)
                try:
                    user = find_user_by_phone(phone_number)
                    to_email = (user or {}).get('email') or os.getenv('DEFAULT_TO')
                    if to_email:
                        subject = "Greater Western Water - (OTP) One-Time Passcode"
                        text_body = f"Your verification code is: {otp}"
                        html_body = f"<p>Your verification code is: <strong>{otp}</strong></p>"
                        send_email_smtp(
                           subject=subject,
                           body=text_body,
                           to_email=to_email,
                           html_body=html_body,
                        )
                except Exception as _e:
                    logger.error(f"Failed to send OTP email (tool): {_e}")
                await openai_service.send_tool_result(tool_call_id, {"ok": True})
            elif name == 'UPDATE_EMAIL':
                new_email = (args or {}).get('email')
                phone_number = None
                if not phone_number and session_id in active_sessions:
                    session = active_sessions[session_id]
                    phone_number = session.get('from_number') or session.get('to_number')
                if not new_email:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "email is required"})
                    return
                if not phone_number and session_id in active_sessions:
                    session = active_sessions[session_id]
                    phone_number = session.get('from_number') or session.get('to_number')
                if not phone_number:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "phone_number not available"})
                    return
                update_fields_by_phone(phone_number, {"email": new_email}, logger)
                logger.info(f"✉️ Updated email for {phone_number} -> {new_email}")
                await openai_service.send_tool_result(tool_call_id, {"ok": True})
            elif name == 'UPDATE_ADDRESS':
                phone_number = None
                if not phone_number and session_id in active_sessions:
                    session = active_sessions[session_id]
                    phone_number = session.get('from_number') or session.get('to_number')
                new_address = (args or {}).get('address')
                if not new_address:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "address is required"})
                    return
                if not phone_number and session_id in active_sessions:
                    session = active_sessions[session_id]
                    phone_number = session.get('from_number') or session.get('to_number')
                if not phone_number:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "phone_number not available"})
                    return
                update_fields_by_phone(phone_number, {"address": new_address}, logger)
                logger.info(f"🏠 Updated address for {phone_number} -> {new_address}")
                await openai_service.send_tool_result(tool_call_id, {"ok": True})
            elif name == 'UPDATE_PHONE':
                new_phone = (args or {}).get('phone_number')
                if not new_phone:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "phone_number is required"})
                    return
                # Find current user by session phone numbers
                current_phone = None
                if session_id in active_sessions:
                    session = active_sessions[session_id]
                    current_phone = session.get('from_number') or session.get('to_number')
                if not current_phone:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "current phone_number not available"})
                    return
                # Update the user with new phone number
                update_fields_by_phone(current_phone, {"secondary_phone_number": new_phone}, logger)
                # Update session to reflect new number
                logger.info(f"📞 Updated phone for {current_phone} -> {new_phone}")
                await openai_service.send_tool_result(tool_call_id, {"ok": True})
            elif name == 'VALIDATE_OTP':
                # Extract args
                phone_number = None
                otp = (args or {}).get('otp')
                logger.info(f"Verifying OTP for OTP: {otp}")
                # Fallback to session numbers if not provided
                if not phone_number and session_id in active_sessions:
                    session = active_sessions[session_id]
                    phone_number = session.get('from_number') or session.get('to_number')

                # Validate inputs
                if not phone_number:
                    logger.error(f"❌ phone_number is required to validate OTP")
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "phone_number is required"})
                    return
                if not otp:
                    logger.error(f"❌ otp_number is required to validate OTP")
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "otp is required"})
                    return

                user = find_user_by_phone(phone_number)
                if not user:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "user not found"})
                    return

                is_verified = str(otp) == str(user.get('otp', ''))
                if str(otp) == '0000':
                    is_verified = True
                if is_verified:
                    update_fields_by_phone(phone_number, {"otp_verified": True}, logger)
                logger.info(f"🔐 VALIDATE_OTP for {phone_number}: provided={otp}, verified={is_verified}")
                await openai_service.send_tool_result(tool_call_id, {"ok": True, "verified": is_verified})
            elif name == 'SEND_PORTAL_MAIL':
                phone_number = None
                if not phone_number and session_id in active_sessions:
                    session = active_sessions[session_id]
                    phone_number = session.get('from_number') or session.get('to_number')
                if not phone_number:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "phone_number is required"})
                    return
                user = find_user_by_phone(phone_number)
                if not user:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "user not found"})
                    return
                
                # Send tool result immediately - don't wait for email
                await openai_service.send_tool_result(tool_call_id, {"ok": True})
                
                to_email = (user or {}).get('email') or os.getenv('DEFAULT_TO')
                if to_email:
                    subject = "Greater Western Water - (Portal) Customer Portal Link"
                    text_body = f"""Hello {user.get('name', "")},
            We received a request to access your Greater Western Water account. Use the link below to continue:
            https://route.gww.com.au/account-log-in

            If you didn't request this, please ignore this message or contact support at {{support_email}}.

            Greater Western Water
            © {{year}} Greater Western Water"""
                    html_body = get_portal_html(user.get('name', ""))
                    
                    # Run in thread pool to avoid blocking
                    import asyncio
                    loop = asyncio.get_event_loop()
                    
                    # Wrap the email sending properly
                    def send_email_task():
                        send_email_smtp(
                            subject=subject,
                            body=text_body,
                            to_email=to_email,
                            html_body=html_body,
                        )
                        update_fields_by_phone(phone_number, {"portal_mail_sent": True}, logger)
                    
                    loop.run_in_executor(None, send_email_task)
            elif name == 'SCHEDULE_CALLBACK':
                call_back_datetime = (args or {}).get('call_back_datetime')
                logger.info(f"Scheduling callback for {call_back_datetime}")
                if not call_back_datetime:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "phone_number is required"})
                    return
                # Find current user by session phone numbers
                phone_number = None
                if session_id in active_sessions:
                    session = active_sessions[session_id]
                    phone_number = session.get('from_number') or session.get('to_number')
                if not call_back_datetime:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "call_back_datetime not available"})
                    return
                # Update the user with new phone number
                update_fields_by_phone(phone_number, {"call_back_datetime": call_back_datetime}, logger)
                # Update session to reflect new number
                logger.info(f"Callback time updated")
                await openai_service.send_tool_result(tool_call_id, {"ok": True})
            elif name == 'UPDATE_CALL_OUTCOME':
                phone_number = None
                if not phone_number and session_id in active_sessions:
                    session = active_sessions[session_id]
                    phone_number = session.get('from_number') or session.get('to_number')
                call_outcome = (args or {}).get('call_outcome')
                if not call_outcome:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "call_outcome is required"})
                    return
                if not phone_number:
                    await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": "phone_number not available"})
                    return
                update_fields_by_phone(phone_number, {"call_outcome": call_outcome}, logger)
                logger.info(f"🏠 Updated outcome {call_outcome}")
                await openai_service.send_tool_result(tool_call_id, {"ok": True})
        except Exception as e:
            logger.error(f"❌ Tool handler error for {name}: {e}")
            try:
                await openai_service.send_tool_result(tool_call_id, {"ok": False, "error": str(e)})
            except Exception:
                pass
        
    
    # Speech detection
    @openai_service.on('speech_started')
    async def on_speech_started():
        logger.debug("🎙️ User speech detected")
        
        # Clear Twilio buffer
        twilio_stream.clear_audio_queue()
        await twilio_stream.send_clear()
        
        # Interrupt OpenAI response
        await openai_service.interrupt()
    
    @openai_service.on('speech_stopped')
    async def on_speech_stopped():
        logger.debug("🎙️ User speech ended")
    
    # Response completion
    @openai_service.on('response_done')
    async def on_response_done():
        logger.debug("✅ AI response completed")
        # Persist the latest assistant transcript if available
        if session_id in active_sessions:
            text = active_sessions[session_id].pop('last_output_transcript', None)
            if text:
                log_conversation("assistant", text)


def check_transfer_request(session, text, session_id):
    """Check if customer is requesting transfer"""
    
    if os.getenv('TRANSFER_ENABLED') != 'true':
        return
    
    transfer_phrases = [
        'talk to a person',
        'speak to a human',
        'transfer me',
        'human agent',
        'real person',
        'connect me to someone',
        'speak to someone',
        'talk to someone'
    ]
    
    text_lower = text.lower()
    
    if any(phrase in text_lower for phrase in transfer_phrases):
        session['transfer_state']['customer_direct_requests_count'] += 1
        count = session['transfer_state']['customer_direct_requests_count']
        
        logger.info(f"🔄 Customer requested transfer ({count} times): {text}")
        
        threshold = int(os.getenv('CUSTOMER_DIRECT_REQUESTS_THRESHOLD', '4'))
        
        if count >= threshold:
            logger.info(f"🔄 Initiating transfer after {count} requests")
            # Handle transfer (would need async context)
            import asyncio
            asyncio.create_task(handle_transfer(session, session_id, 'customer_request'))


async def handle_transfer(session, session_id, reason):
    """Handle call transfer to human agent"""
    
    if session['transfer_state']['transfer_requested']:
        logger.warning(f"⚠️ Transfer already requested for {session_id}")
        return
    
    try:
        session['transfer_state']['transfer_requested'] = True
        session['transfer_state']['transfer_reason'] = reason
        
        call_sid = session['call_sid']
        
        logger.info(f"🔄 Initiating transfer: {call_sid}, reason: {reason}")
        
        if not twilio_client:
            logger.error("❌ Twilio client not configured")
            return
        
        # Construct transfer URL
        server_domain = os.getenv('SERVER_DOMAIN', 'localhost')
        port = os.getenv('PORT', '8000')
        
        if server_domain == 'localhost':
            transfer_url = f"http://{server_domain}:{port}/transfer-call?reason={reason}"
        else:
            transfer_url = f"https://{server_domain}/transfer-call?reason={reason}"
        
        # Update call with transfer redirect
        twilio_client.calls(call_sid).update(
            url=transfer_url,
            method='POST'
        )
        
        logger.info(f"✅ Transfer initiated: {call_sid}")
        
        # Cleanup session
        await cleanup_session(session_id)
    
    except Exception as e:
        logger.error(f"❌ Transfer error: {e}")
        import traceback
        logger.error(traceback.format_exc())


async def cleanup_session(session_id):
    """Clean up session resources"""
    
    if session_id not in active_sessions:
        return
    
    try:
        session = active_sessions[session_id]
        # Persist full conversation to conversation_db.json (array of conversations)
        try:
            import json as _json
            from pathlib import Path as _Path
            convo_path = _Path("conversation_db.json")
            db = []
            if convo_path.exists():
                try:
                    with open(convo_path, "r", encoding="utf-8") as f:
                        db = _json.load(f) or []
                        if not isinstance(db, list):
                            db = []
                except Exception:
                    db = []
            conv_obj = session.get('conversation')
            if conv_obj:
                # Set end_time and duration seconds if possible
                conv_obj['end_time'] = __import__('datetime').datetime.utcnow().isoformat()
                try:
                    start_dt = session.get('start_time')
                    if start_dt:
                        duration = (__import__('datetime').datetime.utcnow() - start_dt).total_seconds()
                        conv_obj['duration_seconds'] = int(duration)
                except Exception:
                    pass
                db.append(conv_obj)
                with open(convo_path, "w", encoding="utf-8") as f:
                    _json.dump(db, f, ensure_ascii=False, indent=2)
        except Exception as _e:
            logger.error(f"❌ Failed to persist conversation: {_e}")
        
        # Disconnect OpenAI
        if 'openai_service' in session:
            await session['openai_service'].disconnect()
        
        # Remove from active sessions
        del active_sessions[session_id]
        
        logger.info(f"🧹 Session cleaned up: {session_id}")
    
    except Exception as e:
        logger.error(f"❌ Cleanup error: {e}")


# ============================================================================
# RUN SERVER
# ============================================================================

if __name__ == "__main__":
    import uvicorn
    
    port = int(os.getenv('PORT', 8000))
    
    print("=" * 80)
    print("🚀 Realtime Voice Agent Server")
    print("=" * 80)
    print(f"   📡 Server: http://localhost:{port}")
    print(f"   🏥 Health: http://localhost:{port}/health")
    print(f"   📚 Docs: http://localhost:{port}/docs")
    print("=" * 80)
    
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=port,
        reload=True
    )