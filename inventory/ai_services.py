import requests
import json
import logging
import time
import re
from django.conf import settings
from django.core.cache import caches

from erp_core.ai._safety import safe_log_text

logger = logging.getLogger('mouss_tec_core')

# =====================================================================
# 🧠 طبقة جلب الكاش المركزي للوكلاء الذكيين
# =====================================================================
def _get_cache():
    """يجلب طبقة الكاش السريعة الذكية للوكلاء لتفادي استهلاك كوتة الـ API"""
    return caches['local_tier'] if 'local_tier' in caches else caches['default']

# =====================================================================
# 🛡️ Cognitive AI Gateway — Together AI for text/JSON, Gemini for vision
# =====================================================================
_TOGETHER_CHAT_URL = 'https://api.together.xyz/v1/chat/completions'
_DEFAULT_TOGETHER_MODEL = 'meta-llama/Llama-3.3-70B-Instruct-Turbo'


def _messages_contain_image(messages):
    for msg in messages:
        content = msg.get('content')
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get('type') == 'image_url':
                    return True
    return False


def _strip_json_fences(text):
    text = re.sub(r'^```json\s*', '', text)
    text = re.sub(r'^```\s*', '', text)
    text = re.sub(r'\s*```$', '', text)
    return text.strip()


# 💸 استهلاك كل نداء AI نصّي (المزوّد + التوكنز) بيتسجّل على الشركة — صفحة «تكلفة الذكاء الاصطناعي»
#    في لوحة المالك بتقارن التكلفة بسعر باقة كل شركة.
import threading as _threading

_usage_local = _threading.local()


def _remember_usage(provider, model, tokens_in, tokens_out):
    _usage_local.last = {'provider': provider, 'model': model,
                         'tokens_in': int(tokens_in or 0), 'tokens_out': int(tokens_out or 0)}


def _log_llm_usage(caller):
    """صف في AILimitTracker للشركة الحالية (من الطلب أو من schema_context في المهام). مايوقفش النداء أبداً."""
    usage = getattr(_usage_local, 'last', None)
    _usage_local.last = None
    if not usage:
        return
    from clients.services.ai_cost import record
    record(usage['provider'], usage['model'], usage['tokens_in'], usage['tokens_out'], caller=caller)


def _call_together_text(messages, json_mode, max_retries):
    api_key = str(getattr(settings, 'TOGETHER_API_KEY', '') or '').strip()
    if not api_key:
        # 🆓 مسار مجاني: لو Together (مدفوع) مش مضبوط، نرجع لـ Gemini Flash
        # عبر مفتاح Google AI Studio المجاني (AI_VISION_API_KEY). كده كل
        # الطبقة النصّية في السيستم تشتغل مجاناً من غير أي مزوّد مدفوع.
        gem_key = str(getattr(settings, 'AI_VISION_API_KEY', '') or '').strip()
        if gem_key:
            logger.info("💡 [COGNITIVE AGENT]: Together غير مضبوط — استخدام Gemini Flash المجاني للنص.")
            return _call_gemini_vision(messages, json_mode=json_mode, max_retries=max_retries)
        logger.warning("⚠️ [COGNITIVE AGENT]: لا TOGETHER_API_KEY ولا AI_VISION_API_KEY — الطبقة النصّية متوقفة.")
        return None

    model = str(getattr(settings, 'TOGETHER_LLM_MODEL', '') or _DEFAULT_TOGETHER_MODEL).strip()
    headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'}

    payload = {
        'model': model,
        'messages': messages,
        'temperature': 0.2,
        'max_tokens': 800,   # ✅ بدون الحد ده الموديل بيولّد response طويل ويعدّي الـ timeout
    }
    if json_mode:
        payload['response_format'] = {'type': 'json_object'}

    last_error = None
    for attempt in range(max_retries):
        try:
            # ✅ Daphne default = 60s؛ نسيب margin مناسب لرد 70B JSON
            response = requests.post(_TOGETHER_CHAT_URL, headers=headers, json=payload, timeout=45)

            if response.status_code == 200:
                try:
                    body = response.json()
                    raw_content = body['choices'][0]['message']['content']
                except (KeyError, IndexError, ValueError) as e:
                    logger.error(f"🔴 [COGNITIVE AGENT]: Malformed Together response: {safe_log_text(response.text, 300)} — {e}")
                    return None
                usage = body.get('usage') or {}
                _remember_usage('together', model, usage.get('prompt_tokens'), usage.get('completion_tokens'))
                if json_mode:
                    raw_content = _strip_json_fences(raw_content)
                return raw_content

            if response.status_code == 429:
                logger.warning(f"⏳ [COGNITIVE AGENT]: Together rate limit. Attempt {attempt + 1}/{max_retries}.")
                time.sleep(2 ** attempt)
                last_error = 'together_429'
                continue

            logger.error(f"🔴 [COGNITIVE AGENT] Together {model} HTTP {response.status_code}: {safe_log_text(response.text, 300)}")
            last_error = f'together_{response.status_code}'
            break

        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            logger.warning(f"⏳ [COGNITIVE AGENT]: Together connection lost. Attempt {attempt + 1}/{max_retries} — {e}")
            time.sleep(2 ** attempt)
            last_error = str(e)
        except Exception as e:
            logger.error(f"🔴 [COGNITIVE AGENT FATAL] Together: {e}")
            last_error = str(e)
            break

    logger.error(f"🛑 [COGNITIVE AGENT]: Together text path exhausted. Last error: {last_error}")
    # 🐛 [FIX]: لو Together وقع (رصيد خلص/مفتاح اتلغى/زحمة) كل الطبقة النصّية كانت بتقف (المستشار بيرجّع
    #    503) مع إن مفتاح Gemini المجاني ممكن يكون مضبوط — نجرّبه قبل ما نستسلم.
    if (str(getattr(settings, 'AI_VISION_API_KEY', '') or '').strip()
            or str(getattr(settings, 'GEMINI_API_KEY', '') or '').strip()):
        logger.warning("🔁 [COGNITIVE AGENT]: Together فشل — بنجرّب Gemini للنص.")
        return _call_gemini_vision(messages, json_mode=json_mode, max_retries=1)
    return None


def stream_llm_text(messages, max_tokens=700, temperature=0.2):
    """⚡ streaming generator — بيرجّع نص الرد قطعة قطعة وهو بيتولّد.

    بيستخدمه repair_atlas علشان الفني يشوف الرد بيتكتب فوراً بدل ما يستنى
    لحد ما الـ 70B يخلّص كل الـ tokens. بيرجّع str deltas (ممكن فاضية تتجاهل).
    لو في صورة في الرسايل → مفيش streaming (Gemini)، بنرمي ValueError عشان
    الـ caller يرجع للمسار العادي.
    """
    if _messages_contain_image(messages):
        raise ValueError('stream_llm_text: image messages not streamable')

    api_key = str(getattr(settings, 'TOGETHER_API_KEY', '') or '').strip()
    if not api_key:
        logger.warning("⚠️ [COGNITIVE AGENT]: TOGETHER_API_KEY missing — stream disabled.")
        return

    model = str(getattr(settings, 'TOGETHER_LLM_MODEL', '') or _DEFAULT_TOGETHER_MODEL).strip()
    headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'}
    payload = {
        'model': model, 'messages': messages,
        'temperature': temperature, 'max_tokens': max_tokens,
        'stream': True,
    }
    try:
        with requests.post(_TOGETHER_CHAT_URL, headers=headers, json=payload,
                           timeout=60, stream=True) as resp:
            if resp.status_code != 200:
                logger.error("🔴 [COGNITIVE AGENT] stream HTTP %s: %s",
                             resp.status_code, safe_log_text(resp.text, 300))
                raise RuntimeError(f'together_stream_{resp.status_code}')
            # ⚠️ مهم: مانستخدمش iter_lines(decode_unicode=True) لأنه بيقطع حروف
            # UTF-8 العربي عند حدود الـ chunk فيطلع رموز متلخبطة (نют��ن).
            # بنجمّع bytes ونقسّم على السطر وندكود سطر **كامل** بس.
            buf = b''
            for chunk in resp.iter_content(chunk_size=None):
                if not chunk:
                    continue
                buf += chunk
                while b'\n' in buf:
                    raw, buf = buf.split(b'\n', 1)
                    line = raw.decode('utf-8', errors='ignore').strip()
                    if not line or not line.startswith('data:'):
                        continue
                    data = line[5:].strip()
                    if data == '[DONE]':
                        return
                    try:
                        delta = json.loads(data)['choices'][0].get('delta', {})
                        piece = delta.get('content')
                    except (KeyError, IndexError, ValueError):
                        continue
                    if piece:
                        yield piece
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
        logger.warning("⏳ [COGNITIVE AGENT]: stream connection lost — %s", e)
        raise


def _call_gemini_vision(messages, json_mode, max_retries):
    """Image-only path. Kept on Gemini until a Together vision model is wired up."""
    # يستخدم مفتاح الرؤية، وإلا مفتاح Gemini العام (نفس مفتاح المستشار الذكي) —
    # عشان الرؤية تشتغل حتى لو المستخدم ضبط GEMINI_API_KEY بس من غير AI_VISION_API_KEY.
    api_key = (str(getattr(settings, 'AI_VISION_API_KEY', '') or '').strip()
               or str(getattr(settings, 'GEMINI_API_KEY', '') or '').strip())
    if not api_key:
        logger.warning("⚠️ [COGNITIVE AGENT]: no vision/Gemini key set — vision layer disabled.")
        return None

    primary_model = 'gemini-2.5-flash'
    fallback_models = ['gemini-2.0-flash', 'gemini-2.0-flash-lite']
    models_to_try = [primary_model] + [m for m in fallback_models if m != primary_model]

    def _build_url(model):
        return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"

    gemini_contents = []
    system_instruction = None
    for msg in messages:
        if msg['role'] == 'system':
            system_instruction = {'parts': [{'text': msg['content']}]}
            continue
        parts = []
        if isinstance(msg['content'], list):
            for item in msg['content']:
                if item.get('type') == 'text':
                    parts.append({'text': item['text']})
                elif item.get('type') == 'image_url':
                    url = item['image_url']['url']
                    # data:<mime>;base64,… — PDF الفواتير الممسوحة بيتبعت application/pdf
                    mime = url[5:url.index(';base64,')] if url.startswith('data:') and ';base64,' in url else ''
                    b64_data = url.split(',', 1)[-1]
                    parts.append({'inline_data': {'mime_type': mime or 'image/jpeg', 'data': b64_data}})
        else:
            parts.append({'text': msg['content']})
        gemini_contents.append({'role': 'user' if msg['role'] == 'user' else 'model', 'parts': parts})

    payload = {'contents': gemini_contents, 'generationConfig': {'temperature': 0.2}}
    if system_instruction:
        payload['systemInstruction'] = system_instruction
    if json_mode:
        payload['generationConfig']['responseMimeType'] = 'application/json'

    headers = {'Content-Type': 'application/json'}
    last_error = None
    for model in models_to_try:
        for attempt in range(max_retries):
            try:
                response = requests.post(_build_url(model), headers=headers, json=payload, timeout=30)
                if response.status_code == 200:
                    try:
                        body = response.json()
                        raw_content = body['candidates'][0]['content']['parts'][0]['text']
                    except (KeyError, IndexError, ValueError) as e:
                        logger.error(f"🔴 [COGNITIVE AGENT]: Malformed Gemini response from {model} — {e}")
                        last_error = 'malformed'
                        break
                    meta = body.get('usageMetadata') or {}
                    _remember_usage('gemini', model, meta.get('promptTokenCount'), meta.get('candidatesTokenCount'))
                    if json_mode:
                        raw_content = _strip_json_fences(raw_content)
                    if model != primary_model:
                        logger.info(f"✅ [COGNITIVE AGENT]: Vision succeeded on fallback {model}")
                    return raw_content
                if response.status_code == 429:
                    logger.warning(f"⏳ [COGNITIVE AGENT]: Vision rate limit {model}. Attempt {attempt + 1}/{max_retries}")
                    time.sleep(2 ** attempt)
                    last_error = 'vision_429'
                    continue
                if response.status_code in (400, 403, 404):
                    logger.warning(f"⚠️ [COGNITIVE AGENT]: Vision model {model} unavailable ({response.status_code}): {safe_log_text(response.text, 200)}")
                    last_error = f'{model}_{response.status_code}'
                    break
                logger.error(f"🔴 [COGNITIVE AGENT ERROR] Vision {model} {response.status_code}: {safe_log_text(response.text, 300)}")
                last_error = f'{model}_{response.status_code}'
                break
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                logger.warning(f"⏳ [COGNITIVE AGENT]: Vision connection lost. Attempt {attempt + 1}/{max_retries} — {e}")
                time.sleep(2 ** attempt)
                last_error = str(e)
            except Exception as e:
                logger.error(f"🔴 [COGNITIVE AGENT FATAL] Vision {model}: {e}")
                last_error = str(e)
                break

    logger.error(f"🛑 [COGNITIVE AGENT]: Vision path exhausted. Last error: {last_error}")
    return None


def call_llm_layer(messages, json_mode=False, max_retries=3, require_pro=False):
    """
    Unified cognitive gateway:
      • Text / JSON  → Together AI (TOGETHER_LLM_MODEL)
      • Vision (image_url in payload) → Gemini, until a Together vision model is wired up.
    Input/output shape preserved so all 9 legacy callers keep working unchanged.
    `require_pro` is accepted for compatibility but currently ignored (single Together model).
    """
    if not getattr(settings, 'ENABLE_AI_PREDICTIONS', False):
        logger.warning("⚠️ [COGNITIVE AGENT]: AI Engine disabled (ENABLE_AI_PREDICTIONS=False).")
        return None

    import sys
    frame = sys._getframe(1)
    if frame.f_code.co_name == 'call_gemini_layer':     # الاسم القديم — نسجّل اللي ناداه هو
        frame = frame.f_back
    caller = f"{frame.f_globals.get('__name__', '?')}.{frame.f_code.co_name}"
    _usage_local.last = None
    if _messages_contain_image(messages):
        result = _call_gemini_vision(messages, json_mode=json_mode, max_retries=max_retries)
    else:
        result = _call_together_text(messages, json_mode=json_mode, max_retries=max_retries)
    _log_llm_usage(caller)
    return result


# 🪡 Deprecated alias — kept temporarily so old imports don't crash.
# All new code MUST call `call_llm_layer` directly. The router decides
# Together-vs-Gemini based on payload (image_url ⇒ Gemini).
def call_gemini_layer(*args, **kwargs):
    logger.warning(
        "⚠️ [DEPRECATED] call_gemini_layer is a misleading alias — use call_llm_layer. "
        "Text/JSON goes to Together AI (Llama-3.3); vision goes to Gemini."
    )
    return call_llm_layer(*args, **kwargs)

# =====================================================================
# 🚗 1. مستشار الأعطال وتوقع قطع الغيار (Diagnostic Bot)
# =====================================================================
def predict_parts_from_dtc(dtc_code):
    dtc_clean = str(dtc_code).strip().upper()
    cache_key = f"mas_ai_dtc_{dtc_clean}"
    
    cache = _get_cache()
    cached_result = cache.get(cache_key)
    if cached_result:
        logger.info(f"⚡ [DIAGNOSTIC BOT]: Served '{dtc_clean}' from semantic cache.")
        return cached_result

    system_instruction = (
        "You are an automotive diagnostic AI agent for BMW & MINI. "
        "Given a DTC, return strictly a JSON object with 'recommendations' (array). "
        "Each object: 'part_name' (Arabic), 'probability' (int 0-100), 'p_n' (string)."
    )
    
    messages = [
        {"role": "system", "content": system_instruction},
        {"role": "user", "content": f"DTC: {dtc_clean}"}
    ]
    
    raw_response = call_llm_layer(messages, json_mode=True)
    if raw_response:
        try:
            parsed_data = json.loads(raw_response)
            cache.set(cache_key, parsed_data, timeout=30 * 24 * 60 * 60)
            return parsed_data
        except json.JSONDecodeError as e:
            logger.error(f"🔴 [DIAGNOSTIC BOT]: JSON Parse Error - {e}")
    return {"recommendations": []}

# =====================================================================
# 👁️ 2. قناص الفواتير (Vision Procurement Bot)
# =====================================================================
def scan_invoice_image_ai(image_base64, mime_type='image/jpeg'):
    system_instruction = (
        "You are a B2B Procurement AI Agent. Extract invoice data. "
        "Return strictly JSON: 'vendor_name' (string), 'invoice_total' (float), "
        "'items' (array: 'part_number' (string), 'name' (Arabic string), 'qty' (int), 'cost' (float))."
    )
    
    messages = [
        {"role": "system", "content": system_instruction},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Extract structured data from this invoice."},
                {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{image_base64}"}}
            ]
        }
    ]
    
    raw_response = call_llm_layer(messages, json_mode=True, max_retries=2, require_pro=True)
    if raw_response:
        try: return json.loads(raw_response)
        except json.JSONDecodeError: pass
    return {"vendor_name": "مجهول", "invoice_total": 0.0, "items": []}


def scan_products_image_ai(image_base64):
    """📸 استخراج قائمة منتجات من صورة (كشف/جرد/قائمة أسعار) لتحميلها للمخزون.

    يرجّع JSON: {'items': [{part_number, name, brand, car_model, qty,
    purchase_price, retail_price}]}. مصمّم للدقة العالية ولأي عدد صفوف.
    """
    system_instruction = (
        "You are a meticulous inventory data-extraction agent for an auto-parts "
        "warehouse. The image is a product/stock list, price list, or handwritten "
        "count sheet (often Arabic). Extract EVERY product row — do not skip, "
        "summarize, or merge rows; if there are 100 rows, return 100 objects. "
        "Return STRICTLY JSON with a single key 'items' — an array of objects with "
        "keys: 'part_number' (string, '' if none), 'name' (Arabic/English string), "
        "'brand' (string, '' if none), 'car_model' (string, '' if none), "
        "'qty' (integer, default 1), 'purchase_price' (float, 0 if none), "
        "'retail_price' (float, 0 if none). Read numbers carefully; never invent "
        "data — leave a field empty/0 when unsure. "
        "IMPORTANT: if the image/table has ANY additional columns or details "
        "beyond those keys (e.g. OEM number, barcode, shelf/location, color, "
        "warranty, engine code, condition, notes), capture them in an 'extra' "
        "object on that item — keys are the column labels exactly as written "
        "(Arabic or English), values are strings. Do not drop any column."
    )
    messages = [
        {"role": "system", "content": system_instruction},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Extract all product rows from this image as JSON."},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"}}
            ]
        }
    ]
    raw_response = call_llm_layer(messages, json_mode=True, max_retries=2, require_pro=True)
    if raw_response:
        try:
            data = json.loads(raw_response)
            if isinstance(data, list):
                return {"items": data}
            return {"items": data.get("items") or []}
        except json.JSONDecodeError:
            pass
    return {"items": []}


def scan_expenses_image_ai(image_base64):
    """🧾 استخراج بنود مصاريف شحنة من صورة (إيصال/فاتورة شحن/جمارك/ورقة بخط اليد).

    يرجّع {'items': [{kind, label, amount, currency}]} — kind واحد من:
    shipping/customs/loading/insurance/travel/food/other.
    """
    system_instruction = (
        "You are an import-costs bookkeeping agent for an auto-parts trader who buys "
        "in the UAE and ships to Egypt. The image is a receipt, freight/customs bill, "
        "or a handwritten list of trip expenses (often Arabic). Extract EVERY cost "
        "line — do not merge or skip lines, and do not add a line for a grand total. "
        "Return STRICTLY JSON with one key 'items': an array of objects with keys "
        "'kind' (one of: shipping, customs, loading, insurance, travel, food, other — "
        "freight/شحن/نولون→shipping, جمارك/تخليص/رسوم جمركية→customs, "
        "تحميل/تنزيل/عتالة/ونش→loading, تأمين→insurance, سفر/طيران/تذاكر/فندق/مواصلات/تاكسي→travel, "
        "أكل/إعاشة/مطعم→food, anything else→other), "
        "'label' (short description as written, Arabic if Arabic), "
        "'amount' (float, the line amount as a number; read digits carefully), "
        "'currency' (string as written, e.g. AED, EGP, USD, درهم, جنيه; '' if none). "
        "Never invent data; if unsure of an amount, skip the line."
    )
    messages = [
        {"role": "system", "content": system_instruction},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Extract all expense lines from this image as JSON."},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"}}
            ]
        }
    ]
    raw_response = call_llm_layer(messages, json_mode=True, max_retries=2, require_pro=True)
    if raw_response:
        try:
            data = json.loads(raw_response)
            if isinstance(data, list):
                return {"items": data}
            return {"items": data.get("items") or []}
        except json.JSONDecodeError:
            pass
    return {"items": []}


def read_part_codes_from_image_ai(image_base64):
    """📸🔢 يقرا أرقام القطعة الظاهرة **جوه** صورة قطعة الغيار (OCR ذكي).

    بيرجّع {'codes': [..]} — كل رقم/كود ممكن يكون رقم قطعة (Part Number) أو
    رقم OEM أو باركود ظاهر على القطعة أو استيكرها. بيستخدمه رفع الصور بالجملة
    عشان يطابق الصورة بالقطعة حتى لو اسم الملف IMG_xxxx مش رقم القطعة.

    ملاحظة: أرقام BMW غالباً 11 خانة وممكن تتكتب مجموعات (3411 6850 568)،
    فبنطلب النسخة زي ما هي + نسخة مضغوطة من غير مسافات عشان المطابقة تنجح.
    """
    system_instruction = (
        "You are an OCR agent that reads the PART NUMBER off an auto-part photo "
        "(usually a BMW/ECU label). Focus on the real part/OEM numbers, NOT dates, "
        "HW/SW versions, factory/batch codes, or region text. "
        "BMW part numbers are typically 7 to 11 digits, sometimes printed in "
        "groups (e.g. '3411 6850 568') and sometimes with a category prefix and an "
        "index suffix (e.g. 'AV 9187798-01', '61.35-9151516-01'). "
        "Return STRICTLY JSON: {'codes': [strings]}, ordered most-likely part "
        "number first. For each part number, include SEVERAL forms so matching can "
        "succeed: (a) exactly as printed, (b) a compact version with no spaces/"
        "dashes/dots, and (c) the CLEAN core number only — digits with the "
        "category letters (AV, AL, …) and the trailing '-01/-02' index removed "
        "(e.g. 'AV 9187798-01' -> '9187798'; '61.35-9151516-01' -> '9151516'). "
        "You may also include a clearly-readable barcode number. Never invent or "
        "guess digits — only what is clearly legible. Empty list if none."
    )
    messages = [
        {"role": "system", "content": system_instruction},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Read every part number / barcode printed on this part."},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"}}
            ]
        }
    ]
    raw_response = call_llm_layer(messages, json_mode=True, max_retries=2, require_pro=True)
    if raw_response:
        try:
            data = json.loads(raw_response)
            codes = data if isinstance(data, list) else (data.get("codes") or [])
            return {"codes": [str(c).strip() for c in codes if str(c).strip()]}
        except (json.JSONDecodeError, AttributeError):
            pass
    return {"codes": []}


def identify_part_photo_ai(image_base64, prev_image_base64=None):
    """📸🚗 يتعرّف على صورة من تصوير المنتجات بالجملة (شاشة «منتجات من الصور»).

    كل صورة يا إمّا **صورة القطعة نفسها** يا إمّا **صورة الليبل/البارت نمبر** بتاعها
    (بتيجي بعد صورة القطعة). بيرجّع:
    {'kind': 'product'|'label', 'part_numbers': [..], 'name_ar', 'name_en', 'brand',
     'car_model', 'car_year', 'chassis': [..], 'part_category', 'handwritten', 'confidence'}

    الكتابة بالقلم على القطعة (زي «06 325» أو «13 535» أو «12 Cooper») معناها
    سنة + موديل العربية اللي اتفكّت منها — بنطلب من الموديل يحوّلها لعربية وشاسيه.
    """
    empty = {"kind": "product", "part_numbers": [], "name_ar": "", "name_en": "",
             "brand": "", "car_model": "", "car_year": "", "chassis": [],
             "part_category": "", "handwritten": "", "confidence": 0,
             "same_as_prev": False}
    system_instruction = (
        "You catalog USED imported car parts (mostly BMW and MINI) from a bulk photo shoot. "
        "Each photo is EITHER (a) the part itself, OR (b) a close-up of the part's "
        "label/sticker showing its part number (e.g. 'BMW AG' sticker with digits and a "
        "barcode). Decide which: kind='label' when the photo's main purpose is showing a "
        "label/sticker/part-number close-up, otherwise kind='product'. "
        "Read every clearly legible part number (BMW numbers are usually 7-11 digits, "
        "sometimes grouped like '6913266-04' or '9 151 516'); give the clean core number "
        "first (e.g. '6913266'), never invent digits. "
        "The seller writes on parts with a marker: '<YY> <model>' like '06 325', '13 535', "
        "'11 328', '12 Cooper', 'E Series' — YY is the car's year (06 → 2006) and the rest "
        "is the model. Use it with the part's look to give the car: brand ('BMW' or 'MINI'), "
        "car_model (e.g. 'BMW 325i E90', 'BMW 535i F10', 'MINI Cooper R56'), car_year "
        "(e.g. '2006'), and chassis codes list (e.g. ['E90']). "
        "Identify the part: name_ar in Egyptian-market Arabic (e.g. 'كفر أنتنا سقف (شارك فين)', "
        "'غطا تانك بنزين', 'مفتاح شبابيك', 'كالون باب') and name_en (e.g. 'Roof shark fin "
        "antenna cover'). part_category: one of electrical, engine, mechanical, brakes, "
        "suspension, cooling, fuel, filters, body, other. "
        "If a PREVIOUS photo is also given, set same_as_prev=true when the CURRENT photo shows "
        "the very same physical part as the previous one from another angle or side (e.g. the "
        "outside then the inside of the same fuel flap, same color, wear and marker writing), "
        "or a close-up of that part's label; otherwise false. "
        "Return STRICTLY JSON with keys: kind, same_as_prev, part_numbers (array), name_ar, name_en, brand, "
        "car_model, car_year, chassis (array), part_category, handwritten (marker text as "
        "written, '' if none), confidence (0-1). Leave a field '' when unsure."
    )
    messages = [
        {"role": "system", "content": system_instruction},
        {"role": "user", "content": [
            {"type": "text", "text": "CURRENT photo — identify it as JSON."},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"}},
        ]},
    ]
    if prev_image_base64:
        # الصورة اللي قبلها عشان يعرف لو دي نفس القطعة من زاوية تانية (برّه/جوّه)
        messages[1]["content"] += [
            {"type": "text", "text": "PREVIOUS photo (only to decide same_as_prev):"},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{prev_image_base64}"}},
        ]
    raw_response = call_llm_layer(messages, json_mode=True, max_retries=3, require_pro=True)
    # 🐛 [FIX]: لو Gemini ماردّش (حد الطلبات 429 / timeout) كنا بنرجّع نتيجة فاضية من غير
    # ما نقول — فالكروت بتطلع فاضية وكأن الروبت شغال. دلوقتي بنعلّم إن التحليل فشل
    # عشان الشاشة تعيد المحاولة وتقول لصاحبها.
    if not raw_response:
        return dict(empty, ai_error=True)
    try:
        data = json.loads(raw_response)
    except (json.JSONDecodeError, TypeError):
        return dict(empty, ai_error=True)
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    if not isinstance(data, dict):
        return dict(empty, ai_error=True)
    out = dict(empty)
    for k in ("name_ar", "name_en", "brand", "car_model", "car_year", "part_category", "handwritten"):
        out[k] = str(data.get(k) or "").strip()
    out["kind"] = "label" if str(data.get("kind") or "").strip().lower() == "label" else "product"
    out["same_as_prev"] = bool(prev_image_base64) and data.get("same_as_prev") in (True, "true", "True", 1)
    for k in ("part_numbers", "chassis"):
        v = data.get(k) or []
        if isinstance(v, str):
            v = [v]
        out[k] = [str(x).strip() for x in v if str(x).strip()][:8]
    try:
        out["confidence"] = max(0.0, min(1.0, float(data.get("confidence") or 0)))
    except (TypeError, ValueError):
        out["confidence"] = 0
    return out


# =====================================================================
# 📈 3. رادار الصيانة الاستباقية (Prognostic Maintenance Bot)
# =====================================================================
def predict_future_failures(brand, model_name, mileage):
    cache_key = f"mas_ai_prog_{brand}_{model_name}_{int(mileage/10000)}k"
    cache = _get_cache()
    cached_result = cache.get(cache_key)
    if cached_result: return cached_result

    system_instruction = (
        "You are a Prognostic AI Agent. Predict top 3 failing parts in the next 10,000 KM. "
        "Return strictly JSON: 'preventive_maintenance' (array: 'system' (string), 'warning_message' (Arabic string), 'urgency' (High/Medium))."
    )
    
    messages = [
        {"role": "system", "content": system_instruction},
        {"role": "user", "content": f"Brand: {brand}, Model: {model_name}, Mileage: {mileage} KM."}
    ]
    
    raw_response = call_llm_layer(messages, json_mode=True)
    if raw_response:
        try:
            parsed_data = json.loads(raw_response)
            cache.set(cache_key, parsed_data, timeout=7 * 24 * 60 * 60)
            return parsed_data
        except Exception: pass
    return {"preventive_maintenance": []}

# =====================================================================
# 🎭 4. محلل مخاطر التسرب (CRM Churn Forensics Bot)
# =====================================================================
def analyze_customer_sentiment(customer_notes_or_complaints):
    if not customer_notes_or_complaints: return {"sentiment": "محايد", "churn_risk_percentage": 0}
    
    system_instruction = (
        "You are a CRM AI Agent. Analyze customer feedback. "
        "Return strictly JSON: 'sentiment' (Arabic string), 'churn_risk_percentage' (int 0-100), 'recommended_action' (Arabic string)."
    )
    
    messages = [
        {"role": "system", "content": system_instruction},
        {"role": "user", "content": f"Feedback: '{customer_notes_or_complaints}'"}
    ]
    
    raw_response = call_llm_layer(messages, json_mode=True)
    if raw_response:
        try: return json.loads(raw_response)
        except Exception: pass
    return {"sentiment": "غير محدد", "churn_risk_percentage": 50, "recommended_action": "مراجعة يدوية"}

# =====================================================================
# 💸 5. وكيل المرونة السعرية والتسعير (Elastic Pricing Bot)
# =====================================================================
def predict_market_price_elasticity(part_name, condition, average_cost):
    """
    🚀 ابتكار: وكيل يغذي الـ Inventory Models و الـ B2B Marketplace.
    يتوقع مؤشر المرونة (1.0 = سعر عادي، 1.5 = طلب عالي وندرة، 0.8 = متوفر بكثرة).
    """
    cache_key = f"mas_ai_elastic_{part_name}_{condition}"
    cache = _get_cache()
    cached_result = cache.get(cache_key)
    if cached_result: return cached_result

    system_instruction = (
        "You are a B2B Automotive Pricing AI Agent. Analyze the part for market elasticity. "
        "Return strictly JSON: 'elasticity_index' (float between 0.7 and 2.0. High > 1 means rare/high demand), "
        "'suggested_retail' (float based on average cost), 'market_status' (Arabic string explaining the index)."
    )
    
    messages = [
        {"role": "system", "content": system_instruction},
        {"role": "user", "content": f"Part: {part_name}, Condition: {condition}, Avg Cost: {average_cost} EGP"}
    ]
    
    raw_response = call_llm_layer(messages, json_mode=True)
    if raw_response:
        try:
            parsed = json.loads(raw_response)
            cache.set(cache_key, parsed, timeout=2 * 24 * 60 * 60)
            return parsed
        except Exception: pass
    return {"elasticity_index": 1.0, "suggested_retail": average_cost * 1.25, "market_status": "طبيعي"}

# =====================================================================
# 🛡️ 6. حارس المرتجعات المرئي (Part Return Vision Guard)
# =====================================================================
# فكرة الحارس: نصوّر القطعة وقت الصرف ونستخرج "بصمة" مرئية لها، ولما
# ترجع نقارن الراجع بالمصروف ونحكم: تنفع ترجع ولا لأ + السبب.
# ملاحظة سياسة: لو الذكاء الاصطناعي مطفي أو مردّش، مبنقبلش ومبنرفضش
# تلقائياً — بنرجّع needs_human عشان القرار يبقى لموظف بشري.

def _vision_unavailable():
    return not getattr(settings, 'ENABLE_AI_PREDICTIONS', False) or (
        not str(getattr(settings, 'AI_VISION_API_KEY', '') or '').strip()
        and not str(getattr(settings, 'GEMINI_API_KEY', '') or '').strip()
    )


def _part_context_line(product_context):
    ctx = product_context or {}
    return (
        f"القطعة المتوقعة: {ctx.get('name', '?')} | "
        f"Part Number: {ctx.get('part_number', '?')} | "
        f"الماركة: {ctx.get('brand', '?')} | "
        f"الحالة عند البيع: {ctx.get('condition', '?')}"
    )


def fingerprint_part_image(image_base64, product_context=None):
    """يحلّل صورة القطعة وقت الصرف ويرجّع بصمة مرئية منظمة (JSON).

    البصمة دي هي مصدر الحقيقة اللي بنقارن عليه وقت الإرجاع.
    """
    if _vision_unavailable():
        return {"available": False, "reason": "vision_disabled"}

    system_instruction = (
        "You are an automotive Part Return Vision Guard. You receive a photo of a "
        "car spare part AT THE MOMENT IT IS SOLD/DISPATCHED. Extract a durable visual "
        "fingerprint so the SAME physical unit can later be re-identified on return, "
        "and any swap or new damage can be detected. "
        "Return STRICTLY JSON with keys: "
        "'part_identity' (object: 'looks_like' Arabic string, 'matches_expected' bool, "
        "'visible_part_numbers' array of strings, 'serial_or_dme' string), "
        "'condition_grade' (one of 'A','B','C'), "
        "'distinctive_marks' (array of short Arabic strings — scratches, casting marks, "
        "stickers, stamps with rough location), "
        "'surface' (object: 'scratches' int, 'cracks' int, 'corrosion' one of 'none'/'light'/'heavy', "
        "'missing_pieces' array of Arabic strings), "
        "'signature' (one concise Arabic sentence uniquely describing this unit), "
        "'confidence' (int 0-100)."
    )
    messages = [
        {"role": "system", "content": system_instruction},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "بصمة القطعة وقت الصرف. " + _part_context_line(product_context)},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"}},
            ],
        },
    ]
    raw = call_llm_layer(messages, json_mode=True, max_retries=2, require_pro=True)
    if raw:
        try:
            data = json.loads(raw)
            data['available'] = True
            return data
        except json.JSONDecodeError as e:
            logger.error(f"🔴 [RETURN GUARD]: fingerprint JSON parse error — {e}")
    return {"available": False, "reason": "no_response"}


def verify_part_return(dispatch_fingerprint, return_image_base64, product_context=None):
    """يقارن صورة القطعة الراجعة ببصمة الصرف ويصدر حكم الإرجاع (JSON).

    baseline = dispatch_fingerprint (بصمة نصية من الصرف). لو مفيش بصمة صرف
    (طلب موقع بدون تصوير محل) بتتبعت None والموديل بيحكم على الحالة العامة فقط
    مع خفض الثقة.
    """
    if _vision_unavailable():
        return {
            "available": False, "returnable": None, "match_score": None,
            "confidence": 0, "needs_human": True,
            "reasons": ["تعذّر التحقق الآلي — مراجعة بشرية مطلوبة"],
            "recommended_action": "مراجعة بشرية",
        }

    baseline_txt = json.dumps(dispatch_fingerprint, ensure_ascii=False) if dispatch_fingerprint else "لا توجد بصمة صرف مسجّلة"
    system_instruction = (
        "You are an automotive Part Return Vision Guard. You are given (1) the stored "
        "visual fingerprint captured when a part was SOLD, and (2) a photo of the part "
        "the customer now wants to RETURN. Decide whether this is the SAME physical unit "
        "and whether it is in acceptable condition to accept the return. "
        "Reject if: it looks like a DIFFERENT unit (serial/part-number mismatch, different "
        "distinctive marks), or it has NEW damage not present at dispatch (cracks, burns, "
        "missing pieces, tampering/opened seals). "
        "If there is no stored fingerprint, judge only general condition and lower confidence. "
        "Return STRICTLY JSON with keys: "
        "'same_part' (bool), 'new_damage' (bool), 'match_score' (int 0-100, how strongly the "
        "returned unit matches the dispatched one), 'returnable' (bool), 'confidence' (int 0-100), "
        "'needs_human' (bool — true when unsure or images are poor), "
        "'reasons' (array of short Arabic strings — if not returnable, EACH reason must clearly "
        "state WHY, e.g. 'الرقم التسلسلي مختلف عن المصروف', 'يوجد كسر جديد في الزاوية'; if "
        "returnable, a short confirmation like 'مطابقة للمصروف وبدون تلف جديد'), "
        "'recommended_action' (Arabic: 'قبول' / 'رفض' / 'مراجعة بشرية')."
    )
    messages = [
        {"role": "system", "content": system_instruction},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": (
                    _part_context_line(product_context)
                    + "\n\nبصمة الصرف المسجّلة (baseline):\n" + baseline_txt
                    + "\n\nدي صورة القطعة الراجعة — قارنها بالبصمة واحكم:"
                )},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{return_image_base64}"}},
            ],
        },
    ]
    raw = call_llm_layer(messages, json_mode=True, max_retries=2, require_pro=True)
    if raw:
        try:
            data = json.loads(raw)
            data['available'] = True
            # صمام أمان: أي حالة غير واضحة تتحوّل لمراجعة بشرية بدل قبول/رفض أعمى
            if data.get('needs_human') or data.get('returnable') is None:
                data['needs_human'] = True
            elif isinstance(data.get('confidence'), (int, float)) and data['confidence'] < 55:
                data['needs_human'] = True
            return data
        except json.JSONDecodeError as e:
            logger.error(f"🔴 [RETURN GUARD]: verify JSON parse error — {e}")
    return {
        "available": False, "returnable": None, "match_score": None,
        "confidence": 0, "needs_human": True,
        "reasons": ["تعذّر التحقق الآلي — مراجعة بشرية مطلوبة"],
        "recommended_action": "مراجعة بشرية",
    }

# =====================================================================
# 📸🤖 7. مطابقة صور القطع + استكمال الأسماء (Bulk Image Match Bot)
# =====================================================================
# يخدم صفحة «رفع صور بالجملة الذكية»: يقرا رقم البارت المطبوع على القطعة
# في الصورة ويقول تطابق القطعة المخصّصة ولا لأ، ويقترح اسم عربي لو ناقص.

def read_part_from_image(image_base64, expected_part_number=''):
    """👁️ يقرا أرقام البارت/الباركود المطبوعة على القطعة في الصورة، ويقول إذا
    كانت تطابق الرقم المتوقّع، ويقترح اسم عربي مختصر للقطعة.

    يرجّع dict: {available, visible_part_numbers[], best_part_number,
    matches_expected(bool|None), suggested_name, confidence}. لو الـAI مطفي
    أو مردّش → {available: False}.
    """
    if _vision_unavailable():
        return {"available": False}
    expected = str(expected_part_number or '').strip()
    system_instruction = (
        "You are an auto-parts image-matching agent for a BMW/MINI warehouse. "
        "You receive ONE photo of a single car spare part. "
        "1) Read EVERY part number, OEM number, or barcode PRINTED/STAMPED/LABELLED on "
        "the part itself — never invent one. 2) If an expected part number is given, decide "
        "whether ANY number you can read matches it (ignore spaces, dashes and letter case). "
        "3) Suggest a concise Arabic name for the part from how it looks (e.g. 'كنترول ABS', "
        "'طرمبة مياه', 'دينامو'). "
        "Return STRICTLY JSON with keys: 'visible_part_numbers' (array of strings, [] if "
        "none readable), 'best_part_number' (string — the clearest one, or ''), "
        "'matches_expected' (true / false / null — null if no expected number was given or "
        "nothing is readable), 'suggested_name' (Arabic string, '' if unsure), "
        "'confidence' (int 0-100)."
    )
    user_text = "اقرأ أرقام البارت من صورة القطعة دي واقترح اسمها."
    if expected:
        user_text += f"\nالرقم المتوقّع لهذه القطعة: {expected} — هل يطابق أي رقم ظاهر في الصورة؟"
    messages = [
        {"role": "system", "content": system_instruction},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"}},
            ],
        },
    ]
    raw = call_llm_layer(messages, json_mode=True, max_retries=2, require_pro=True)
    if raw:
        try:
            data = json.loads(raw)
            data['available'] = True
            return data
        except json.JSONDecodeError as e:
            logger.error(f"🔴 [BULK IMG MATCH]: JSON parse error — {e}")
    return {"available": False}


def suggest_part_name(part_number, brand='BMW'):
    """🧠 يقترح اسم عربي مختصر لقطعة غيار من رقم البارت (من غير صورة) باستخدام
    Gemini مباشرةً (مش Together). يرجّع str ('' لو مش متأكد بدرجة كافية). متكاش."""
    pn = str(part_number or '').strip()
    if not pn:
        return ''
    if _vision_unavailable():
        return ''
    cache = _get_cache()
    cache_key = f"mas_ai_pn_name_{brand}_{pn}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    system_instruction = (
        "You are an auto-parts catalog agent for BMW & MINI. Given a manufacturer part "
        "number, return the common Arabic name of that spare part. Return STRICTLY JSON: "
        "{'name': Arabic string, 'confidence': int 0-100}. If you are not reasonably sure, "
        "return an empty name."
    )
    messages = [
        {"role": "system", "content": system_instruction},
        {"role": "user", "content": f"Brand: {brand}. Part number: {pn}."},
    ]
    # نستخدم Gemini للنص هنا بدل Together (تو جزر) بناءً على طلب الاستخدام.
    raw = _call_gemini_vision(messages, json_mode=True, max_retries=3)
    name = ''
    if raw:
        try:
            data = json.loads(raw)
            if int(data.get('confidence') or 0) >= 60:
                name = str(data.get('name') or '').strip()
        except Exception:
            pass
    cache.set(cache_key, name, timeout=30 * 24 * 60 * 60)
    return name
