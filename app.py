from flask import Flask, request, jsonify
from flask_cors import CORS
import json, os, aiohttp, asyncio, requests, binascii, random
from datetime import datetime
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from google.protobuf.json_format import MessageToJson
import like_pb2, like_count_pb2, uid_generator_pb2
from google.protobuf.message import DecodeError
import time
import logging

# Pengaturan logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

ACCOUNTS_FILE = 'accounts.json'

# ============= FUNGSI UTAMA =============

# Memuat akun dari file
def load_accounts():
    if os.path.exists(ACCOUNTS_FILE):
        with open(ACCOUNTS_FILE, 'r') as f:
            return json.load(f)
    return {}

# Mendapatkan akun acak
def get_random_accounts(count):
    accounts = load_accounts()
    if not accounts:
        return {}
    
    account_items = list(accounts.items())
    
    if count >= len(account_items):
        return dict(account_items)
    
    selected = random.sample(account_items, count)
    return dict(selected)

# ============= FUNGSI TOKEN =============

# Mengambil token tanpa batas waktu
async def fetch_token(session, uid, password):
    url = f"https://emoterara.pages.dev/api?action=jwt_generate&uid={uid}&password={password}"
    try:
        async with session.get(url) as res:
            if res.status == 200:
                text = await res.text()
                try:
                    data = json.loads(text)
                    if isinstance(data, list) and len(data) > 0 and "token" in data[0]:
                        return {"uid": uid, "token": data[0]["token"], "status": "success"}
                    elif isinstance(data, dict) and "token" in data:
                        return {"uid": uid, "token": data["token"], "status": "success"}
                    else:
                        return {"uid": uid, "token": None, "status": "failed", "reason": "Tidak ada token dalam respons"}
                except json.JSONDecodeError:
                    return {"uid": uid, "token": None, "status": "failed", "reason": "JSON tidak valid"}
            else:
                return {"uid": uid, "token": None, "status": "failed", "reason": f"HTTP {res.status}"}
    except Exception as e:
        return {"uid": uid, "token": None, "status": "failed", "reason": str(e)}

# Mengambil semua token
async def get_tokens_live(limit=None):
    if limit and limit > 0:
        accounts = get_random_accounts(limit)
    else:
        accounts = load_accounts()
    
    if not accounts:
        return [], {}, []
    
    async with aiohttp.ClientSession() as session:
        tasks = [fetch_token(session, uid, password) for uid, password in accounts.items()]
        results = await asyncio.gather(*tasks)
    
    successful_tokens = []
    failed_accounts = {}
    successful_accounts = []
    
    for result in results:
        if result["status"] == "success" and result["token"]:
            successful_tokens.append(result["token"])
            successful_accounts.append(result["uid"])
        else:
            failed_accounts[result["uid"]] = result.get("reason", "Error tidak diketahui")
    
    return successful_tokens, failed_accounts, successful_accounts

# ============= FUNGSI ENKRIPSI =============

def encrypt_message(plaintext):
    key = b'Yg&tc%DEuh6%Zc^8'
    iv = b'6oyZDr22E3ychjM%'
    cipher = AES.new(key, AES.MODE_CBC, iv)
    return binascii.hexlify(cipher.encrypt(pad(plaintext, AES.block_size))).decode()

def create_uid_proto(uid):
    pb = uid_generator_pb2.uid_generator()
    pb.saturn_ = int(uid)
    pb.garena = 1
    return pb.SerializeToString()

def create_like_proto(uid):
    pb = like_pb2.like()
    pb.uid = int(uid)
    return pb.SerializeToString()

def decode_protobuf(binary):
    try:
        pb = like_count_pb2.Info()
        pb.ParseFromString(binary)
        return pb
    except DecodeError:
        return None

# ============= FUNGSI REQUEST =============

# Membuat request tanpa timeout
def make_request(enc_uid, token):
    url = "https://clientbp.ggpolarbear.com/GetPlayerPersonalShow"
    headers = {
        'User-Agent': "Dalvik/2.1.0 (Linux; U; Android 9; ASUS_Z01QD Build/PI)",
        'Connection': "Keep-Alive",
        'Accept-Encoding': "gzip",
        'Authorization': f"Bearer {token}",
        'Content-Type': "application/x-www-form-urlencoded",
        'Expect': "100-continue",
        'X-Unity-Version': "2018.4.11f1",
        'X-GA': "v1 1",
        'ReleaseVersion': "OB54"
    }
    try:
        res = requests.post(url, data=bytes.fromhex(enc_uid), headers=headers, verify=False)
        return decode_protobuf(res.content)
    except Exception as e:
        logger.error(f"Error di make_request: {e}")
        return None

# Mengirim like dengan penanganan error yang lebih baik
async def send_request(enc_uid, token, index, total):
    url = "https://clientbp.ggpolarbear.com/LikeProfile"
    headers = {
        'User-Agent': "Dalvik/2.1.0 (Linux; U; Android 9; ASUS_Z01QD Build/PI)",
        'Connection': "Keep-Alive",
        'Accept-Encoding': "gzip",
        'Authorization': f"Bearer {token}",
        'Content-Type': "application/x-www-form-urlencoded",
        'Expect': "100-continue",
        'X-Unity-Version': "2018.4.11f1",
        'X-GA': "v1 1",
        'ReleaseVersion': "OB54"
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, data=bytes.fromhex(enc_uid), headers=headers, ssl=False) as r:
                status = r.status
                logger.info(f"Like {index+1}/{total}: Status {status}")
                return {"status": status, "success": status == 200, "token": token[:20] + "..."}
    except Exception as e:
        logger.error(f"Error di send_request {index+1}/{total}: {e}")
        return {"status": None, "success": False, "error": str(e), "token": token[:20] + "..."}

# Mengirim like untuk semua token dengan tracking
async def send_likes(uid, tokens):
    enc_uid = encrypt_message(create_like_proto(uid))
    total = len(tokens)
    logger.info(f"📤 Mengirim {total} like ke UID {uid}")
    
    # Buat task untuk setiap token
    tasks = []
    for i, token in enumerate(tokens):
        task = send_request(enc_uid, token, i, total)
        tasks.append(task)
    
    # Jalankan semua task dan tunggu SEMUANYA selesai
    results = await asyncio.gather(*tasks, return_exceptions=True)
    
    # Proses hasil
    successful = []
    failed = []
    errors = []
    
    for i, result in enumerate(results):
        if isinstance(result, Exception):
            errors.append({
                "index": i,
                "error": str(result),
                "token": tokens[i][:20] + "..."
            })
        elif isinstance(result, dict):
            if result.get("success", False):
                successful.append(result)
            else:
                failed.append(result)
        else:
            errors.append({
                "index": i,
                "error": "Unknown result type",
                "token": tokens[i][:20] + "..."
            })
    
    logger.info(f"✅ Like selesai: Berhasil={len(successful)}, Gagal={len(failed)}, Error={len(errors)}")
    
    return {
        "successful": successful,
        "failed": failed,
        "errors": errors,
        "total": len(tokens),
        "success_count": len(successful),
        "failed_count": len(failed) + len(errors)
    }

# ============= ENDPOINT API =============

# Endpoint utama untuk like
@app.route('/like', methods=['GET', 'OPTIONS'])
def like_handler():
    # Handle CORS preflight
    if request.method == 'OPTIONS':
        response = jsonify({'message': 'OK'})
        response.headers.add('Access-Control-Allow-Origin', '*')
        response.headers.add('Access-Control-Allow-Headers', 'Content-Type,Authorization')
        response.headers.add('Access-Control-Allow-Methods', 'GET,POST,OPTIONS')
        return response

    uid = request.args.get("uid")
    if not uid:
        return jsonify({"error": "UID tidak ditemukan"}), 400
    
    # Parameter jumlah akun
    try:
        jumlah = int(request.args.get("jumlah", 0))
        if jumlah <= 0:
            jumlah = None
    except ValueError:
        jumlah = None

    try:
        start_time = time.time()
        
        logger.info(f"🔍 Mencari token untuk UID {uid} dengan {jumlah if jumlah else 'semua'} akun")
        
        # Ambil semua token
        tokens, failed_accounts, successful_accounts = asyncio.run(get_tokens_live(jumlah))
        
        logger.info(f"📊 Token ditemukan: {len(tokens)} dari {len(successful_accounts)} akun berhasil")
        
        if not tokens:
            return jsonify({
                "error": "Tidak ada token yang valid",
                "total_akun_dicoba": len(failed_accounts) + len(successful_accounts),
                "akun_berhasil": len(successful_accounts),
                "akun_gagal": len(failed_accounts),
                "detail_akun_gagal": failed_accounts
            }), 401

        # Ambil data sebelum like
        enc_uid = encrypt_message(create_uid_proto(uid))
        
        # Coba dengan token pertama
        before = make_request(enc_uid, tokens[0])
        if not before:
            for token in tokens[1:10]:
                before = make_request(enc_uid, token)
                if before:
                    break
        
        if not before:
            return jsonify({
                "error": "Gagal mengambil data pemain",
                "total_token": len(tokens),
                "akun_berhasil": len(successful_accounts),
                "akun_gagal": len(failed_accounts)
            }), 500

        # Parse data sebelum
        before_data = json.loads(MessageToJson(before))
        likes_before = int(before_data.get("AccountInfo", {}).get("Likes", 0))
        nickname = before_data.get("AccountInfo", {}).get("PlayerNickname", "Tidak Diketahui")
        
        logger.info(f"👤 Pemain: {nickname} (UID: {uid}) - Like saat ini: {likes_before}")

        # Kirim like - TUNGGU SEMUA SELESAI
        logger.info(f"🚀 Memulai pengiriman like untuk {len(tokens)} akun...")
        like_results = asyncio.run(send_likes(uid, tokens))
        
        # Ambil data setelah like
        after = make_request(enc_uid, tokens[0])
        if not after:
            for token in tokens[1:10]:
                after = make_request(enc_uid, token)
                if after:
                    break
                
        likes_after = likes_before
        if after:
            after_data = json.loads(MessageToJson(after))
            likes_after = int(after_data.get("AccountInfo", {}).get("Likes", 0))

        elapsed_time = time.time() - start_time
        
        logger.info(f"✅ Selesai! Like bertambah: {likes_after - likes_before}")

        return jsonify({
            "nama_pemain": nickname,
            "UID": uid,
            "like_sebelum": likes_before,
            "like_sesudah": likes_after,
            "like_yang_diberikan": likes_after - likes_before,
            "request_berhasil": like_results["success_count"],
            "request_gagal": like_results["failed_count"],
            "total_request": like_results["total"],
            "akun_digunakan": len(tokens),
            "akun_berhasil": len(successful_accounts),
            "akun_gagal": len(failed_accounts),
            "detail_akun_gagal": failed_accounts,
            "detail_like": {
                "berhasil": like_results["successful"][:10],  # Tampilkan 10 pertama
                "gagal": like_results["failed"][:10],
                "error": like_results["errors"][:10]
            },
            "waktu_eksekusi": f"{elapsed_time:.2f} detik",
            "status": 1 if likes_after > likes_before else 2
        })

    except Exception as e:
        logger.error(f"Error di like_handler: {str(e)}")
        return jsonify({"error": f"Error internal: {str(e)}"}), 500

# Endpoint untuk mengambil token
@app.route('/tokens', methods=['GET'])
def get_tokens():
    try:
        limit = request.args.get("jumlah", type=int, default=None)
        tokens, failed_accounts, successful_accounts = asyncio.run(get_tokens_live(limit))
        return jsonify({
            "total": len(tokens),
            "token": tokens,
            "akun_berhasil": len(successful_accounts),
            "akun_gagal": len(failed_accounts),
            "detail_akun_gagal": failed_accounts
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# Endpoint untuk melihat jumlah akun
@app.route('/accounts', methods=['GET'])
def get_accounts_count():
    accounts = load_accounts()
    return jsonify({
        "total_akun": len(accounts),
        "tersedia": len(accounts)
    })

# Endpoint untuk cek status semua akun
@app.route('/accounts-status', methods=['GET'])
def get_accounts_status():
    accounts = load_accounts()
    if not accounts:
        return jsonify({"total": 0, "pesan": "Tidak ada akun ditemukan"})
    
    tokens, failed_accounts, successful_accounts = asyncio.run(get_tokens_live(None))
    
    return jsonify({
        "total_akun": len(accounts),
        "token_berhasil": len(tokens),
        "akun_berhasil": len(successful_accounts),
        "akun_gagal": len(failed_accounts),
        "detail_akun_gagal": failed_accounts,
        "tingkat_keberhasilan": f"{(len(successful_accounts)/len(accounts)*100):.2f}%" if accounts else "0%",
        "daftar_akun": {
            "berhasil": successful_accounts,
            "gagal": list(failed_accounts.keys())
        }
    })

# Halaman utama
@app.route('/')
def home():
    return jsonify({
        "status": "online",
        "pesan": "API Like Berjalan ✅ - SEMUA like akan diproses!",
        "versi": "5.0",
        "fitur": [
            "Mengambil token dari SEMUA akun",
            "Mengirim like ke SEMUA akun tanpa terkecuali",
            "Menunggu SEMUA like selesai sebelum merespon",
            "Detail lengkap setiap request like",
            "Logging untuk monitoring"
        ],
        "endpoint": {
            "/like": {
                "method": "GET",
                "deskripsi": "Kirim like ke pemain",
                "parameter": {
                    "uid": "Wajib - UID pemain",
                    "jumlah": "Opsional - Jumlah akun acak yang digunakan (default: semua)"
                },
                "contoh": "/like?uid=123456789&jumlah=51"
            },
            "/tokens": {
                "method": "GET",
                "deskripsi": "Ambil semua token"
            },
            "/accounts": {
                "method": "GET",
                "deskripsi": "Lihat jumlah total akun"
            },
            "/accounts-status": {
                "method": "GET",
                "deskripsi": "Cek status SEMUA akun"
            }
        }
    })

# ============= CORS HANDLER =============

@app.after_request
def after_request(response):
    response.headers.add('Access-Control-Allow-Origin', '*')
    response.headers.add('Access-Control-Allow-Headers', 'Content-Type,Authorization')
    response.headers.add('Access-Control-Allow-Methods', 'GET,PUT,POST,DELETE,OPTIONS')
    return response

# ============= MAIN =============

if __name__ == '__main__':
    print("="*50)
    print("🚀 API Like Berjalan!")
    print("✅ SEMUA like akan diproses!")
    print("⏳ Menunggu SEMUA selesai sebelum merespon")
    print("📊 Support 51+ akun sekaligus")
    print("="*50)
    app.run(host='0.0.0.0', port=3000, debug=False, threaded=True)