"""
OpenAI Realtime API Service
Handles WebSocket connection to OpenAI's Realtime Voice API
"""

import asyncio
import json
import logging
import base64
from typing import Optional, Callable, Dict
import websockets
from collections import defaultdict


class OpenAIService:
    """OpenAI Realtime API client"""
    
    def __init__(self, api_key: str, logger: logging.Logger, to_number: Optional[str] = None):
        self.api_key = api_key
        self.logger = logger
        self.to_number = to_number
        self.ws = None
        self.is_connected = False
        self.event_handlers = defaultdict(list)
        
        # OpenAI Realtime API endpoint
        self.url = "wss://api.openai.com/v1/realtime?model=gpt-4o-realtime-preview-2025-06-03"
    
    def on(self, event: str):
        """Decorator to register event handlers"""
        def decorator(func: Callable):
            self.event_handlers[event].append(func)
            return func
        return decorator
    
    async def emit(self, event: str, *args, **kwargs):
        """Emit event to all registered handlers"""
        for handler in self.event_handlers[event]:
            if asyncio.iscoroutinefunction(handler):
                await handler(*args, **kwargs)
            else:
                handler(*args, **kwargs)
    
    async def connect(self):
        """Connect to OpenAI Realtime API"""
        try:
            self.logger.info("🔌 Connecting to OpenAI Realtime API...")
            
            # Connect with API key in headers
            self.ws = await websockets.connect(
                self.url,
                extra_headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "OpenAI-Beta": "realtime=v1"
                }
            )
            
            self.is_connected = True
            self.logger.info("✅ Connected to OpenAI Realtime API")
            
            # Start listening for messages
            asyncio.create_task(self._listen())
            
            # Send session configuration
            await self._configure_session()
        
        except Exception as e:
            self.logger.error(f"❌ OpenAI connection error: {e}")
            raise
    
    async def _configure_session(self):
        """Configure the OpenAI session"""
        try:
            config = {
                "type": "session.update",
                "session": {
                    "modalities": ["text", "audio"],
                    "instructions": "You are a helpful AI assistant on a phone call.",
                    "voice": "alloy",
                    "input_audio_format": "g711_ulaw",
                    "output_audio_format": "g711_ulaw",
                    "input_audio_transcription": {
                        "model": "whisper-1"
                    },
                    "turn_detection": {
                        "type": "semantic_vad",
                        "eagerness": "high", 
                        "create_response": True,
                         "interrupt_response": True,
                    },
                    "temperature": 0.8,
                    "max_response_output_tokens": 4096,
                    "tools": [
                        {
                            "type": "function",
                            "name": "VALIDATE_CUSTOMER",
                            "description": "Validate customer by full name and fetch their profile",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "name": {"type": "string", "description": "Customer full name"}
                                },
                                "required": ["name"]
                            }
                        },
                        {
                            "type": "function",
                            "name": "VALIDATE_OTP",
                            "description": "Validate OTP by comparing to the last 4 digits of the phone number",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "phone_number": {
                                        "type": "string",
                                        "description": "E.164 phone number (defaults to current caller)"
                                    },
                                    "otp": {
                                        "type": "string",
                                        "description": "One-time passcode to verify"
                                    }
                                },
                                "required": ["otp"]
                            }
                        },
                        {
                            "type": "function",
                            "name": "SEND_OTP",
                            "description": "Send a one-time passcode to the customer and store it in DB",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "phone_number": {
                                        "type": "string",
                                        "description": "Target E.164 phone number (defaults to current caller)"
                                    }
                                },
                                "required": []
                            }
                        },
                        {
                            "type": "function",
                            "name": "UPDATE_EMAIL",
                            "description": "Update the customer's email address in the database",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "email": {
                                        "type": "string",
                                        "description": "New email address"
                                    },
                                    "phone_number": {
                                        "type": "string",
                                        "description": "Target E.164 phone number (defaults to current caller)"
                                    }
                                },
                                "required": ["email", "phone_number"]
                            }
                        },
                        {
                            "type": "function",
                            "name": "UPDATE_ADDRESS",
                            "description": "Update the customer's address in the database",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "address": {
                                        "type": "string",
                                        "description": "New address including suburb and postcode"
                                    },
                                    "phone_number": {
                                        "type": "string",
                                        "description": "Target E.164 phone number (defaults to current caller)"
                                    }
                                },
                                "required": ["address", "phone_number"]
                            }
                        },
                        {
                            "type": "function",
                            "name": "UPDATE_PHONE",
                            "description": "Update the customer's phone number in the database",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "phone_number": {
                                        "type": "string",
                                        "description": "New E.164 phone number"
                                    }
                                },
                                "required": ["phone_number"]
                            }
                        },
                        {
                            "type": "function",
                            "name": "SEND_PORTAL_MAIL",
                            "description": "SEND PORTAL MAIL TO THE CUSTOMER",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "phone_number": {
                                        "type": "string",
                                        "description": "New E.164 phone number"
                                    }
                                },
                                "required": ["phone_number"]
                            }
                        },
                        {
                            "type": "function",
                            "name": "SCHEDULE_CALLBACK",
                            "description": "SCHEDULE A CALLBACK FOR THE CUSTOMER",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "call_back_datetime": {
                                        "type": "string",
                                        "description": "Call back Date and Time"
                                    }
                                },
                                "required": ["call_back_time"]
                            }
                        }
                    ]
                }
            }
            
            await self.ws.send(json.dumps(config))
            self.logger.info("⚙️ Session configured")
        
        except Exception as e:
            self.logger.error(f"❌ Session config error: {e}")
    
    async def _listen(self):
        """Listen for messages from OpenAI"""
        try:
            async for message in self.ws:
                try:
                    data = json.loads(message)
                    await self._handle_message(data)
                
                except json.JSONDecodeError as e:
                    self.logger.error(f"❌ JSON decode error: {e}")
                except Exception as e:
                    self.logger.error(f"❌ Message handling error: {e}")
        
        except websockets.exceptions.ConnectionClosed:
            self.logger.warning("⚠️ OpenAI connection closed")
            self.is_connected = False
        except Exception as e:
            self.logger.error(f"❌ Listen error: {e}")
            self.is_connected = False
    
    async def _handle_message(self, data: Dict):
        """Handle incoming messages from OpenAI"""
        
        msg_type = data.get('type')
        
        # ─────────────────────────────────────────────────
        # AUDIO OUTPUT - AI speaking
        # ─────────────────────────────────────────────────
        if msg_type == 'response.audio.delta':
            audio_data = data.get('delta')
            if audio_data:
                await self.emit('audio', audio_data)
        
        # ─────────────────────────────────────────────────
        # TRANSCRIPTS - User and assistant
        # ─────────────────────────────────────────────────
        elif msg_type == 'conversation.item.input_audio_transcription.completed':
            transcript = data.get('transcript', '')
            await self.emit('transcript', transcript, True)
        
        elif msg_type == 'conversation.item.input_audio_transcription.delta':
            transcript = data.get('delta', '')
            await self.emit('transcript', transcript, False)
        
        elif msg_type == 'response.audio_transcript.delta':
            transcript = data.get('delta', '')
            await self.emit('output_transcript', transcript)
        
        elif msg_type == 'response.audio_transcript.done':
            transcript = data.get('transcript', '')
            await self.emit('output_transcript', transcript)
        
        # ─────────────────────────────────────────────────
        # SPEECH DETECTION
        # ─────────────────────────────────────────────────
        elif msg_type == 'input_audio_buffer.speech_started':
            await self.emit('speech_started')
        
        elif msg_type == 'input_audio_buffer.speech_stopped':
            await self.emit('speech_stopped')
        
        # ─────────────────────────────────────────────────
        # RESPONSE COMPLETION
        # ─────────────────────────────────────────────────
        elif msg_type == 'response.done':
            await self.emit('response_done')

        # ─────────────────────────────────────────────────
        # TOOL/FUNCTION CALLING - FIXED
        # ─────────────────────────────────────────────────
        elif msg_type == 'response.output_item.done':
            # This is where function calls are delivered
            item = data.get('item', {})
            if item.get('type') == 'function_call':
                call_id = item.get('call_id')
                name = item.get('name')
                arguments_str = item.get('arguments', '{}')
                
                try:
                    args = json.loads(arguments_str)
                except Exception as e:
                    self.logger.error(f"❌ Failed to parse function arguments: {e}")
                    args = {}
                
                self.logger.info(f"🔧 Function call: {name} with args: {args}")
                await self.emit('tool_call', name, args, call_id)
        
        # ─────────────────────────────────────────────────
        # ERRORS
        # ─────────────────────────────────────────────────
        elif msg_type == 'error':
            error = data.get('error', {})
            # Downgrade benign cancel error to debug to avoid noisy logs
            if error.get('code') == 'response_cancel_not_active':
                self.logger.debug(f"ℹ️ OpenAI benign cancel: {error}")
            else:
                self.logger.error(f"❌ OpenAI error: {error}")
        
        else:
            self.logger.debug(f"Unhandled message type: {msg_type}")

    async def send_tool_result(self, tool_call_id: str, result: Dict):
        """Send tool/function result back to OpenAI - FIXED"""
        try:
            if not self.is_connected or not self.ws:
                self.logger.warning("⚠️ Not connected to OpenAI")
                return
            
            # First, create the function call output item
            message = {
                "type": "conversation.item.create",
                "item": {
                    "type": "function_call_output",
                    "call_id": tool_call_id,
                    "output": json.dumps(result)
                }
            }
            await self.ws.send(json.dumps(message))
            self.logger.debug(f"📤 Sent tool result for {tool_call_id}")
            
            # Then request the model to generate a response
            response_message = {
                "type": "response.create"
            }
            await self.ws.send(json.dumps(response_message))
            self.logger.debug(f"📤 Requested response after tool result")
            
        except Exception as e:
            self.logger.error(f"❌ Send tool result error: {e}")

    async def speak(self, text: str):
        """Prompt the assistant to immediately speak the provided text."""
        try:
            if not self.is_connected or not self.ws:
                self.logger.warning("⚠️ Not connected to OpenAI")
                return
            message = {
                "type": "response.create",
                "response": {
                    "instructions": text,
                    "modalities": ["audio", "text"],
                }
            }
            await self.ws.send(json.dumps(message))
            self.logger.info("🗣️ Triggered greeting response")
        except Exception as e:
            self.logger.error(f"❌ Speak error: {e}")
    
    async def send_audio(self, audio_base64: str):
        """
        Send audio to OpenAI (from customer)
        
        Args:
            audio_base64: Base64 encoded μ-law audio from Twilio
        """
        try:
            if not self.is_connected or not self.ws:
                self.logger.warning("⚠️ Not connected to OpenAI")
                return
            
            message = {
                "type": "input_audio_buffer.append",
                "audio": audio_base64
            }
            
            await self.ws.send(json.dumps(message))
        
        except Exception as e:
            self.logger.error(f"❌ Send audio error: {e}")
    
    async def send_system_message(self, text: str):
        """
        Send system message to OpenAI
        
        Args:
            text: System instruction text
        """
        try:
            if not self.is_connected or not self.ws:
                self.logger.warning("⚠️ Not connected to OpenAI")
                return
            
            message = {
                "type": "conversation.item.create",
                "item": {
                    "type": "message",
                    "role": "system",
                    "content": [
                        {
                            "type": "input_text",
                            "text": text
                        }
                    ]
                }
            }
            
            await self.ws.send(json.dumps(message))
            self.logger.info(f"📤 System message sent: {text[:50]}...")
        
        except Exception as e:
            self.logger.error(f"❌ Send system message error: {e}")
    
    async def interrupt(self):
        """Interrupt current AI response"""
        try:
            if not self.is_connected or not self.ws:
                return
            
            message = {
                "type": "response.cancel"
            }
            
            await self.ws.send(json.dumps(message))
            self.logger.debug("🛑 Response interrupted")
        
        except Exception as e:
            self.logger.error(f"❌ Interrupt error: {e}")
    
    async def disconnect(self):
        """Disconnect from OpenAI"""
        try:
            self.is_connected = False
            
            if self.ws:
                await self.ws.close()
                self.logger.info("🔌 Disconnected from OpenAI")
        
        except Exception as e:
            self.logger.error(f"❌ Disconnect error: {e}")