#!/usr/bin/env python3
"""
mailcow Alias Generator
Flask server to automatically create aliases via mailcow API
"""

import os
import json
import hmac
import hashlib
from functools import wraps
import requests
from flask import Flask, request, jsonify, send_from_directory
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from itsdangerous import BadSignature, URLSafeTimedSerializer
from werkzeug.security import check_password_hash
import logging
from datetime import datetime, timedelta
# The bundled widget (altcha.js, v3.1.0) speaks the ALTCHA v1 challenge
# protocol. altcha-python 2.x made the v2 protocol the default and moved v1
# behind the *_v1 names, so pin the v1 API explicitly rather than relying on
# the unsuffixed helpers.
from altcha import ChallengeOptionsV1, create_challenge_v1, verify_solution_v1

__version__ = "1.0.11"  # x-release-please-version

# Upper bound for the ALTCHA challenge's random number. The widget solves the
# challenge by brute force up to this value, so raising it costs the client
# more work. Tests solve challenges with the same bound, hence the constant.
ALTCHA_MAX_NUMBER = 10000

# Logging configuration
# In Docker, we only log to console (best practice for containers)
if os.getenv('DOCKER_CONTAINER'):
    # Docker environment - console logging only
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[logging.StreamHandler()]
    )
    log_dir = '/app/logs'  # For compatibility with log saving functions
else:
    # Local environment - try file logging with fallback
    log_dir = '/app/logs'
    log_file = os.path.join(log_dir, 'mailcow_alias.log')
    
    handlers = [logging.StreamHandler()]
    try:
        os.makedirs(log_dir, exist_ok=True)
        handlers.append(logging.FileHandler(log_file))
    except (PermissionError, OSError) as e:
        print(f"Warning: Cannot write to log file {log_file}: {e}")
        print("Logging will only be available in console.")
    
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=handlers
    )
logger = logging.getLogger(__name__)

# Prefixes used by Werkzeug-generated password hashes.
_HASH_PREFIXES = ('pbkdf2:', 'scrypt:', 'argon2')

# Login session: a signed, HttpOnly cookie, checked by every protected route.
SESSION_COOKIE = 'alias_session'
SESSION_MAX_AGE = 12 * 3600  # seconds

app = Flask(__name__)

# Rate limiting (brute-force protection). Limits are opt-in per route via the
# decorator below. Uses in-memory storage by default — note that with multiple
# gunicorn workers each worker keeps its own counters, so the effective limit is
# multiplied by the worker count. Set RATELIMIT_STORAGE_URI (e.g. a redis:// URL)
# for a shared, strict limit across workers.
limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    default_limits=[],
    storage_uri=os.getenv('RATELIMIT_STORAGE_URI', 'memory://'),
)


@app.errorhandler(429)
def ratelimit_handler(e):
    """Return a JSON body for rate-limit errors so the frontend can display them."""
    return jsonify({'error': 'Too many attempts. Please wait a moment and try again.'}), 429

# Default configuration
DEFAULT_CONFIG = {
    "mailcow_url": "https://mail.example.com",
    "api_key": "YOUR_MAILCOW_API_KEY",
    "domains": ["example.com", "example2.com"],
    "default_domain": "example.com",
    "sogo_visible": True,
    "altcha_enabled": False,
    # Captcha provider: "local" (built-in, uses altcha_hmac_key) or
    # "gatecha" (delegate challenge/verify to a self-hosted GateCHA server).
    "altcha_provider": "local",
    "altcha_hmac_key": "head -c32 /dev/urandom | base64",
    # Only used when altcha_provider == "gatecha":
    "gatecha_url": "https://gatecha.example.com",
    "gatecha_api_key": "gk_your_api_key",
    "port": 5000,
    "users": {
        "user1": {
            "password": "password_user1",
            "default_redirect": "user1@example.com",
            "description": "First user"
        },
        "user2": {
            "password": "password_user2",
            "default_redirect": "user2@example.com",
            "description": "Second user"
        }
    }
}

def load_config():
    """Load configuration from config.json file"""
    config_file = 'config.json'
    
    if not os.path.exists(config_file):
        logger.warning(f"Configuration file {config_file} not found. Creating sample file.")
        with open('config.sample.json', 'w', encoding='utf-8') as f:
            json.dump(DEFAULT_CONFIG, f, indent=2, ensure_ascii=False)
        
        logger.error("Please copy config.sample.json to config.json and configure your settings.")
        return None
    
    try:
        with open(config_file, 'r', encoding='utf-8') as f:
            config = json.load(f)
        
        # Support both old 'domain' format and new 'domains' format
        if 'domain' in config and 'domains' not in config:
            # Convert old single domain format to new format
            config['domains'] = [config['domain']]
            config['default_domain'] = config['domain']

        # Check required parameters
        required_keys = ['mailcow_url', 'api_key']
        for key in required_keys:
            if not config.get(key) or config[key] == DEFAULT_CONFIG.get(key):
                logger.error(f"Parameter '{key}' missing or not configured in config.json")
                return None

        # Check domains configuration
        if not config.get('domains') or not isinstance(config['domains'], list) or len(config['domains']) == 0:
            logger.error("Parameter 'domains' missing or not configured properly in config.json")
            return None

        # Set default_domain if not specified
        if not config.get('default_domain'):
            config['default_domain'] = config['domains'][0]

        # Warn if any user still uses a plaintext password instead of a hash.
        plaintext_users = [
            uid for uid, uc in config.get('users', {}).items()
            if uc.get('password') and not str(uc['password']).startswith(_HASH_PREFIXES)
        ]
        if plaintext_users:
            logger.warning(
                "Plaintext password(s) detected for user(s): %s. "
                "Generate hashes with `python generate_password_hash.py` and "
                "replace the password values in config.json.",
                ', '.join(plaintext_users)
            )

        return config
    except json.JSONDecodeError as e:
        logger.error(f"JSON format error in config.json: {e}")
        return None
    except Exception as e:
        logger.error(f"Error loading configuration: {e}")
        return None

MAX_REDIRECTS = 2

def parse_redirects(value):
    """Split a comma-separated redirect list; None if an address is invalid or there are too many"""
    addresses = []
    for address in value.split(','):
        address = address.strip().lower()
        local, _, domain = address.partition('@')
        if not local or not domain or '@' in domain or any(c.isspace() or c in ';<>"' for c in address):
            return None
        if address not in addresses:
            addresses.append(address)
    return addresses if len(addresses) <= MAX_REDIRECTS else None

def create_mailcow_alias(alias_email, redirect_to, config):
    """Create an alias in mailcow via API"""
    
    # mailcow API URL for aliases
    api_url = f"{config['mailcow_url'].rstrip('/')}/api/v1/add/alias"
    
    # Headers for authentication
    headers = {
        'X-API-Key': config['api_key'],
        'Content-Type': 'application/json'
    }
    
    # Data to create the alias
    data = {
        'address': alias_email,
        'goto': redirect_to,
        'active': 1,
        'sogo_visible': 1 if config.get('sogo_visible', True) else 0
    }
    
    try:
        logger.info(f"Creating alias {alias_email} -> {redirect_to}")
        
        response = requests.post(api_url, headers=headers, json=data, timeout=10)
        
        if response.status_code == 200:
            result = response.json()
            
            # Handle mailcow API response format (array of objects)
            if isinstance(result, list) and len(result) > 0:
                first_result = result[0]
                if first_result.get('type') == 'success':
                    logger.info(f"Alias created successfully: {alias_email}")
                    return True, "Alias created successfully"
                else:
                    error_msg = first_result.get('msg', 'Unknown error')
                    if isinstance(error_msg, list):
                        error_msg = ' '.join(str(x) for x in error_msg)
                    logger.error(f"mailcow API error: {error_msg}")
                    return False, error_msg
            # Fallback for other response formats
            elif isinstance(result, dict):
                if result.get('type') == 'success':
                    logger.info(f"Alias created successfully: {alias_email}")
                    return True, "Alias created successfully"
                else:
                    error_msg = result.get('msg', 'Unknown error')
                    logger.error(f"mailcow API error: {error_msg}")
                    return False, error_msg
            else:
                logger.error(f"Unexpected API response format: {result}")
                return False, "Unexpected API response format"
        else:
            logger.error(f"HTTP error {response.status_code}: {response.text}")
            return False, f"HTTP error {response.status_code}"
            
    except requests.exceptions.Timeout:
        logger.error("Timeout connecting to mailcow")
        return False, "Connection timeout"
    except requests.exceptions.ConnectionError:
        logger.error("Unable to connect to mailcow")
        return False, "Unable to connect to mailcow server"
    except Exception as e:
        logger.error(f"Unexpected error: {e}")
        return False, "Unexpected error while creating the alias"

def check_alias_exists(alias_email, config):
    """Check if an alias already exists"""
    
    api_url = f"{config['mailcow_url'].rstrip('/')}/api/v1/get/alias/all"
    
    headers = {
        'X-API-Key': config['api_key'],
        'Content-Type': 'application/json'
    }
    
    try:
        response = requests.get(api_url, headers=headers, timeout=10)
        
        if response.status_code == 200:
            aliases_data = response.json()
            
            # Handle different response formats from mailcow API
            if isinstance(aliases_data, list):
                aliases = aliases_data
            elif isinstance(aliases_data, dict):
                # Sometimes the API returns a dict with aliases in a specific key
                aliases = aliases_data.get('data', aliases_data.get('aliases', []))
                if not isinstance(aliases, list):
                    aliases = []
            else:
                aliases = []
            
            # Check if alias exists
            for alias in aliases:
                if isinstance(alias, dict) and alias.get('address') == alias_email:
                    return True
        
        return False
        
    except Exception as e:
        logger.warning(f"Unable to check alias existence: {e}")
        return False

def create_altcha_challenge(config):
    """Create a new ALTCHA challenge"""
    try:
        altcha_hmac_key = config.get('altcha_hmac_key')
        if not altcha_hmac_key:
            logger.error("ALTCHA HMAC key not configured")
            return None, "ALTCHA not configured"
        
        # Create challenge options
        options = ChallengeOptionsV1(
            expires=datetime.now() + timedelta(hours=1),
            max_number=ALTCHA_MAX_NUMBER,
            hmac_key=altcha_hmac_key,
        )

        # Create the challenge
        challenge = create_challenge_v1(options)
        logger.info("ALTCHA challenge created successfully")
        
        return challenge, None
        
    except Exception as e:
        logger.error(f"Error creating ALTCHA challenge: {e}")
        return None, "ALTCHA error"

def verify_altcha_via_gatecha(payload, config):
    """Verify an ALTCHA solution against a self-hosted GateCHA server.

    GateCHA (https://gatecha.org) exposes an ALTCHA-compatible verify endpoint:
        POST {gatecha_url}/api/v1/verify?apiKey=gk_xxx   body: {"payload": "..."}
        -> {"ok": true|false, ...}
    """
    gatecha_url = config.get('gatecha_url')
    api_key = config.get('gatecha_api_key')

    if not gatecha_url or not api_key:
        logger.error("GateCHA URL or API key not configured")
        return False, "GateCHA not configured"

    verify_url = f"{gatecha_url.rstrip('/')}/api/v1/verify"

    try:
        response = requests.post(
            verify_url,
            params={'apiKey': api_key},
            json={'payload': payload},
            timeout=10,
        )

        if response.status_code == 200 and response.json().get('ok'):
            logger.info("ALTCHA solution verified successfully via GateCHA")
            return True, "Valid solution"

        logger.warning(
            f"GateCHA rejected the solution (HTTP {response.status_code})"
        )
        return False, "Invalid solution"

    except requests.exceptions.RequestException as e:
        logger.error(f"Error contacting GateCHA server: {e}")
        return False, "GateCHA verification error"


def verify_altcha_solution(payload, config, check_expires=True):
    """Verify an ALTCHA solution using the configured provider"""
    # Delegate to GateCHA when configured as the provider.
    if config.get('altcha_provider', 'local') == 'gatecha':
        return verify_altcha_via_gatecha(payload, config)

    try:
        altcha_hmac_key = config.get('altcha_hmac_key')
        if not altcha_hmac_key:
            logger.error("ALTCHA HMAC key not configured")
            return False, "ALTCHA not configured"
        
        # Verify the solution
        ok, err = verify_solution_v1(payload, altcha_hmac_key, check_expires=check_expires)
        
        if err:
            logger.warning(f"ALTCHA verification error: {err}")
            return False, str(err)
        elif ok:
            logger.info("ALTCHA solution verified successfully")
            return True, "Valid solution"
        else:
            logger.warning("Invalid ALTCHA solution")
            return False, "Invalid solution"
            
    except Exception as e:
        logger.error(f"Error verifying ALTCHA solution: {e}")
        return False, "ALTCHA verification error"

def password_matches(stored, provided):
    """Compare a provided password against the stored value in constant time.

    Recommended: store a Werkzeug hash (see generate_password_hash.py), e.g.
    "pbkdf2:sha256:...". For backward compatibility, legacy plaintext passwords
    are still accepted and compared with a constant-time check to avoid timing
    attacks. Plaintext storage is discouraged.
    """
    if not stored or provided is None:
        return False

    if stored.startswith(_HASH_PREFIXES):
        try:
            return check_password_hash(stored, provided)
        except Exception as e:
            logger.error(f"Error checking password hash: {e}")
            return False

    # Legacy plaintext password — constant-time comparison.
    return hmac.compare_digest(str(stored), str(provided))


def authenticate_user(password, config):
    """Authenticate user and return user info if successful"""
    # Check multi-user configuration
    users = config.get('users', {})

    matched_user = None
    # Iterate over every user (no early break) so authentication time does not
    # depend on which entry matched, preventing user enumeration via timing.
    for user_id, user_config in users.items():
        if password_matches(user_config.get('password'), password):
            matched_user = (user_id, user_config)

    if matched_user:
        user_id, user_config = matched_user
        return {
            'user_id': user_id,
            'default_redirect': user_config.get('default_redirect', 'user@example.com'),
            'description': user_config.get('description', f'User {user_id}')
        }

    return None

def _session_serializer(config):
    """Signer for session cookies.

    The key is derived from the mailcow API key: it is secret, mandatory, and
    shared by all gunicorn workers, so there is nothing more to configure.
    """
    key = hmac.new(str(config['api_key']).encode(), b'alias-generator-session',
                   hashlib.sha256).digest()
    return URLSafeTimedSerializer(key, salt='session')


def current_user(config):
    """Return (user_id, user_config) for a valid session cookie, else None."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    try:
        session = _session_serializer(config).loads(token, max_age=SESSION_MAX_AGE)
        user_id, proof = session['user'], session['proof']
        user_config = config.get('users', {})[user_id]
    except (BadSignature, KeyError, TypeError):
        return None
    if not hmac.compare_digest(str(proof), _session_proof(config, user_id, user_config)):
        return None
    return user_id, user_config


def _session_proof(config, user_id, user_config):
    """Ties a session to the current password: changing it ends the session."""
    # scrypt: legacy plaintext passwords must stay costly to guess from a cookie.
    # Only computed once the cookie's signature is known to be ours.
    salt = f"{config['api_key']}:{user_id}".encode()
    return hashlib.scrypt(str(user_config.get('password')).encode(), salt=salt,
                          n=2**14, r=8, p=1).hex()


def require_session(view):
    """Reject the request unless it carries a valid session cookie."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        config = load_config()
        if not config:
            return jsonify({'error': 'Invalid configuration'}), 500
        if not current_user(config):
            return jsonify({'error': 'Authentication required'}), 401
        return view(*args, **kwargs)
    return wrapper


@app.route('/')
def index():
    """Home page"""
    return send_from_directory('.', 'index.html')

@app.route('/login')
def login():
    """Login page"""
    return send_from_directory('.', 'login.html')

@app.route('/favicon.ico')
def favicon():
    """Serve favicon.ico"""
    return send_from_directory('.', 'favicon.ico')

@app.route('/favicon.svg')
def favicon_svg():
    """Serve favicon.svg"""
    return send_from_directory('.', 'favicon.svg')

@app.route('/altcha.js')
def altcha_js():
    """Serve altcha.js"""
    return send_from_directory('.', 'altcha.js')


@app.route('/api/create-alias', methods=['POST'])
@require_session
def create_alias():
    """Endpoint to create an alias"""
    
    # Load configuration
    config = load_config()
    if not config:
        return jsonify({'error': 'Invalid configuration'}), 500
    
    try:
        data = request.get_json()
        
        if not data:
            return jsonify({'error': 'Missing JSON data'}), 400
        
        alias_email = data.get('alias', '').strip().lower()
        redirect_to = data.get('redirectTo', '').strip().lower()

        # Data validation
        if not alias_email or not redirect_to:
            return jsonify({'error': 'Alias and redirect address required'}), 400

        # Check email format
        redirects = parse_redirects(redirect_to)
        if '@' not in alias_email or not redirects:
            return jsonify({'error': 'Invalid email format'}), 400
        # mailcow expects several destinations as a comma-separated list
        redirect_to = ','.join(redirects)

        # Check that alias uses one of the allowed domains
        allowed_domains = config.get('domains', [])
        if not any(alias_email.endswith(f"@{domain}") for domain in allowed_domains):
            domains_list = ', '.join(allowed_domains)
            return jsonify({'error': f'Alias must use one of the allowed domains: {domains_list}'}), 400
        
        # Check if alias already exists (temporarily disabled due to API format issues)
        # if check_alias_exists(alias_email, config):
        #     return jsonify({'error': 'This alias already exists'}), 409
        
        # Create alias
        success, message = create_mailcow_alias(alias_email, redirect_to, config)
        
        if success:
            # Activity log
            log_entry = {
                'timestamp': datetime.now().isoformat(),
                'alias': alias_email,
                'redirect_to': redirect_to,
                'status': 'success'
            }
            
            # Save to JSON log file
            try:
                alias_log_file = os.path.join(log_dir, 'alias_log.json')
                with open(alias_log_file, 'a', encoding='utf-8') as f:
                    f.write(json.dumps(log_entry, ensure_ascii=False) + '\n')
            except Exception as e:
                logger.warning(f"Unable to save log: {e}")
            
            return jsonify({
                'success': True,
                'message': message,
                'alias': alias_email,
                'redirect_to': redirect_to
            })
        else:
            return jsonify({'error': message}), 400
            
    except Exception as e:
        logger.error(f"Error creating alias: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/status')
def status():
    """Endpoint to check API status"""
    config = load_config()
    
    if not config:
        return jsonify({
            'status': 'error',
            'message': 'Invalid configuration'
        }), 500
    
    # Test connection to mailcow
    try:
        api_url = f"{config['mailcow_url'].rstrip('/')}/api/v1/get/domain/all"
        headers = {'X-API-Key': config['api_key']}
        
        response = requests.get(api_url, headers=headers, timeout=5)
        
        if response.status_code == 200:
            result = {'status': 'ok', 'connection': 'success'}
            # The health check only needs the HTTP status; details are for users.
            if current_user(config):
                result.update({
                    'mailcow_url': config['mailcow_url'],
                    'domains': config.get('domains', []),
                    'default_domain': config.get('default_domain'),
                })
            return jsonify(result)
        else:
            return jsonify({
                'status': 'error',
                'message': f'mailcow connection error: {response.status_code}'
            }), 500
            
    except Exception as e:
        logger.error(f"Unable to connect to mailcow: {e}")
        return jsonify({
            'status': 'error',
            'message': 'Unable to connect to mailcow'
        }), 500

@app.route('/api/config')
def get_config():
    """Captcha settings for the login page, plus user settings once logged in"""
    config = load_config()
    
    if not config:
        return jsonify({
            'status': 'error',
            'message': 'Invalid configuration'
        }), 500
    
    # Tell the frontend which URL the ALTCHA widget should use for its challenge.
    # Local provider serves it from this app; GateCHA serves it from its own host.
    altcha_provider = config.get('altcha_provider', 'local')
    if altcha_provider == 'gatecha':
        gatecha_url = config.get('gatecha_url', '').rstrip('/')
        api_key = config.get('gatecha_api_key', '')
        altcha_challenge_url = f"{gatecha_url}/api/v1/challenge?apiKey={api_key}"
    else:
        altcha_challenge_url = '/api/altcha/challenge'

    result = {
        'authenticated': False,
        'altcha_enabled': config.get('altcha_enabled', False),
        'altcha_provider': altcha_provider,
        'altcha_challenge_url': altcha_challenge_url,
    }

    user = current_user(config)
    if user:
        result.update({
            'authenticated': True,
            'version': __version__,
            'domains': config.get('domains', [config.get('domain', 'example.com')]),
            'default_domain': config.get('default_domain', config.get('domains', ['example.com'])[0]),
            'default_redirect': user[1].get('default_redirect', 'user@example.com'),
            'multi_user_enabled': True,
        })
    return jsonify(result)

@app.route('/api/altcha/challenge', methods=['GET'])
def get_altcha_challenge():
    """Endpoint to get an ALTCHA challenge"""
    config = load_config()
    
    if not config:
        return jsonify({'error': 'Invalid configuration'}), 500
    
    # Check if ALTCHA is enabled
    if not config.get('altcha_enabled', False):
        return jsonify({'error': 'ALTCHA not enabled'}), 400

    # In GateCHA mode the widget fetches its challenge directly from the GateCHA
    # server; this local endpoint is not used.
    if config.get('altcha_provider', 'local') == 'gatecha':
        return jsonify({'error': 'Challenges are served by the GateCHA server'}), 400

    try:
        challenge, error = create_altcha_challenge(config)
        
        if error:
            return jsonify({'error': error}), 500
        
        return jsonify({
            'algorithm': challenge.algorithm,
            'challenge': challenge.challenge,
            'salt': challenge.salt,
            'signature': challenge.signature
        })
        
    except Exception as e:
        logger.error(f"Error creating ALTCHA challenge: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/auth', methods=['POST'])
@limiter.limit("10 per minute; 50 per hour")
def authenticate():
    """Endpoint to authenticate with password"""
    config = load_config()
    
    if not config:
        return jsonify({'error': 'Invalid configuration'}), 500
    
    try:
        data = request.get_json()
        if not data or 'password' not in data:
            return jsonify({'error': 'Password required'}), 400
        
        # ALTCHA verification if enabled
        if config.get('altcha_enabled', False):
            altcha_payload = data.get('altcha')
            if not altcha_payload:
                return jsonify({'error': 'ALTCHA solution required'}), 400
            
            # Verify ALTCHA solution
            valid, error_msg = verify_altcha_solution(altcha_payload, config)
            if not valid:
                return jsonify({'error': f'ALTCHA verification failed: {error_msg}'}), 400
        
        provided_password = data['password']
        
        # Authenticate user with new multi-user system
        user_info = authenticate_user(provided_password, config)
        
        if user_info:
            logger.info(f"User authenticated: {user_info['user_id']} ({user_info['description']})")
            response = jsonify({
                'success': True,
                'message': 'Authentication successful',
                'user': {
                    'id': user_info['user_id'],
                    'default_redirect': user_info['default_redirect'],
                    'description': user_info['description']
                }
            })
            user_id = user_info['user_id']
            token = _session_serializer(config).dumps({
                'user': user_id,
                'proof': _session_proof(config, user_id, config['users'][user_id]),
            })
            # Plain HTTP must keep working for local installs; behind a TLS
            # proxy the cookie is never sent in clear.
            https = request.is_secure or request.headers.get('X-Forwarded-Proto') == 'https'
            response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_MAX_AGE,
                                httponly=True, samesite='Strict', secure=https)
            return response
        else:
            logger.warning("Failed authentication attempt")
            return jsonify({'error': 'Invalid password'}), 401
            
    except Exception as e:
        logger.error(f"Authentication error: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/logout', methods=['POST'])
def logout():
    """Drop the session cookie"""
    response = jsonify({'success': True})
    response.delete_cookie(SESSION_COOKIE, samesite='Strict', httponly=True)
    return response


if __name__ == '__main__':
    # Load configuration to get port
    config = load_config()
    port = config.get('port', 5000) if config else 5000
    
    print("🚀 Starting mailcow Alias Generator...")
    print("📝 Make sure you have configured the config.json file")
    print(f"🌐 Interface available at http://localhost:{port}")
    
    # Use debug=False for production-like behavior
    app.run(debug=False, host='0.0.0.0', port=port)