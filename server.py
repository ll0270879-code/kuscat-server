from flask import Flask, request, jsonify
from flask_cors import CORS
import os
import logging
import json
import time
import sqlite3
import yt_dlp
import urllib.request
import urllib.parse

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

DB_PATH = '/tmp/dotify.db'
SC_CLIENT_ID = 'QhVEWrrJKvW4uSU5u5EoI0FTXYUGzy5k'

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    try:
        conn = get_db()
        c = conn.cursor()
        c.execute('CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS tracks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, artist TEXT NOT NULL, duration INTEGER, cover_url TEXT, audio_url TEXT, source TEXT)')
        c.execute('CREATE TABLE IF NOT EXISTS playlists (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, name TEXT NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS playlist_tracks (id INTEGER PRIMARY KEY AUTOINCREMENT, playlist_id INTEGER NOT NULL, track_id INTEGER NOT NULL, position INTEGER)')
        c.execute('CREATE TABLE IF NOT EXISTS favorites (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, track_id INTEGER NOT NULL, UNIQUE(user_id, track_id))')
        c.execute('CREATE TABLE IF NOT EXISTS downloads (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, track_id INTEGER NOT NULL, UNIQUE(user_id, track_id))')
        c.execute('CREATE TABLE IF NOT EXISTS subscribed_artists (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, artist_id TEXT NOT NULL, artist_name TEXT NOT NULL, artist_image TEXT, UNIQUE(user_id, artist_id))')
        conn.commit()
        conn.close()
        log.info("DB OK")
    except Exception as e:
        log.error(f"DB ERROR: {e}")
        raise

init_db()

_stream_cache = {}
CACHE_TTL = 3600

@app.route('/')
def index():
    return jsonify({'status': 'ok', 'youtube': True, 'soundcloud': True})

@app.route('/auth/register', methods=['POST'])
def register():
    init_db()
    try:
        data = request.json
        username = data.get('username')
        password = data.get('password')
        conn = get_db()
        cursor = conn.execute('INSERT INTO users (username, password) VALUES (?, ?)', (username, password))
        conn.commit()
        user_id = cursor.lastrowid
        conn.close()
        return jsonify({'ok': True, 'user_id': user_id})
    except sqlite3.IntegrityError:
        return jsonify({'ok': False, 'error': 'username уже занят'}), 409
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/auth/login', methods=['POST'])
def login():
    init_db()
    try:
        data = request.json
        username = data.get('username')
        password = data.get('password')
        conn = get_db()
        user = conn.execute('SELECT id FROM users WHERE username=? AND password=?', (username, password)).fetchone()
        conn.close()
        if user:
            return jsonify({'ok': True, 'user_id': user['id']})
        return jsonify({'ok': False, 'error': 'неверный логин или пароль'}), 401
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/tracks/search', methods=['GET'])
def search_tracks():
    q = request.args.get('q', '')
    conn = get_db()
    tracks = conn.execute('SELECT * FROM tracks WHERE title LIKE ? OR artist LIKE ?', (f'%{q}%', f'%{q}%')).fetchall()
    conn.close()
    return jsonify([dict(t) for t in tracks])

@app.route('/favorites/add', methods=['POST'])
def add_favorite():
    init_db()
    try:
        data = request.json
        conn = get_db()
        conn.execute('INSERT INTO favorites (user_id, track_id) VALUES (?, ?)', (data['user_id'], data['track_id']))
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except sqlite3.IntegrityError:
        return jsonify({'ok': False, 'error': 'уже в избранном'}), 409
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/favorites/remove', methods=['POST'])
def remove_favorite():
    data = request.json
    conn = get_db()
    conn.execute('DELETE FROM favorites WHERE user_id=? AND track_id=?', (data['user_id'], data['track_id']))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})

@app.route('/favorites/list', methods=['GET'])
def list_favorites():
    user_id = request.args.get('user_id')
    conn = get_db()
    tracks = conn.execute('SELECT t.* FROM tracks t JOIN favorites f ON t.id=f.track_id WHERE f.user_id=?', (user_id,)).fetchall()
    conn.close()
    return jsonify([dict(t) for t in tracks])

@app.route('/playlists/list', methods=['GET'])
def list_playlists():
    user_id = request.args.get('user_id')
    conn = get_db()
    playlists = conn.execute('SELECT p.*, COUNT(pt.track_id) as track_count FROM playlists p LEFT JOIN playlist_tracks pt ON p.id=pt.playlist_id WHERE p.user_id=? GROUP BY p.id', (user_id,)).fetchall()
    conn.close()
    return jsonify([dict(p) for p in playlists])

@app.route('/playlists/create', methods=['POST'])
def create_playlist():
    init_db()
    data = request.json
    conn = get_db()
    cursor = conn.execute('INSERT INTO playlists (user_id, name) VALUES (?, ?)', (data['user_id'], data['name']))
    conn.commit()
    playlist_id = cursor.lastrowid
    conn.close()
    return jsonify({'ok': True, 'playlist_id': playlist_id})

@app.route('/playlists/add_track', methods=['POST'])
def add_track_to_playlist():
    data = request.json
    conn = get_db()
    max_pos = conn.execute('SELECT MAX(position) FROM playlist_tracks WHERE playlist_id=?', (data['playlist_id'],)).fetchone()[0] or 0
    conn.execute('INSERT INTO playlist_tracks (playlist_id, track_id, position) VALUES (?, ?, ?)', (data['playlist_id'], data['track_id'], max_pos + 1))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})

@app.route('/downloads/add', methods=['POST'])
def add_download():
    init_db()
    try:
        data = request.json
        conn = get_db()
        conn.execute('INSERT INTO downloads (user_id, track_id) VALUES (?, ?)', (data['user_id'], data['track_id']))
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except sqlite3.IntegrityError:
        return jsonify({'ok': False, 'error': 'уже скачано'}), 409
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/downloads/list', methods=['GET'])
def list_downloads():
    user_id = request.args.get('user_id')
    conn = get_db()
    tracks = conn.execute('SELECT t.* FROM tracks t JOIN downloads d ON t.id=d.track_id WHERE d.user_id=?', (user_id,)).fetchall()
    conn.close()
    return jsonify([dict(t) for t in tracks])

@app.route('/artists/subscribe', methods=['POST'])
def subscribe_artist():
    init_db()
    try:
        data = request.json
        conn = get_db()
        conn.execute('INSERT INTO subscribed_artists (user_id, artist_id, artist_name, artist_image) VALUES (?, ?, ?, ?)',
                     (data['user_id'], data['artist_id'], data['artist_name'], data.get('artist_image', '')))
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except sqlite3.IntegrityError:
        return jsonify({'ok': False, 'error': 'уже подписан'}), 409
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/artists/unsubscribe', methods=['POST'])
def unsubscribe_artist():
    data = request.json
    conn = get_db()
    conn.execute('DELETE FROM subscribed_artists WHERE user_id=? AND artist_id=?', (data['user_id'], data['artist_id']))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})

@app.route('/artists/subscribed', methods=['GET'])
def list_subscribed_artists():
    user_id = request.args.get('user_id')
    conn = get_db()
    artists = conn.execute('SELECT * FROM subscribed_artists WHERE user_id=?', (user_id,)).fetchall()
    conn.close()
    return jsonify([dict(a) for a in artists])

@app.route('/sync', methods=['GET'])
def sync():
    init_db()
    user_id = request.args.get('user_id')
    conn = get_db()
    favorites = conn.execute('SELECT track_id FROM favorites WHERE user_id=?', (user_id,)).fetchall()
    playlists = conn.execute('SELECT p.*, COUNT(pt.track_id) as track_count FROM playlists p LEFT JOIN playlist_tracks pt ON p.id=pt.playlist_id WHERE p.user_id=? GROUP BY p.id', (user_id,)).fetchall()
    downloads = conn.execute('SELECT track_id FROM downloads WHERE user_id=?', (user_id,)).fetchall()
    artists = conn.execute('SELECT * FROM subscribed_artists WHERE user_id=?', (user_id,)).fetchall()
    conn.close()
    return jsonify({
        'favorites': [dict(f) for f in favorites],
        'playlists': [dict(p) for p in playlists],
        'downloads': [dict(d) for d in downloads],
        'artists': [dict(a) for a in artists]
    })

# ===== YOUTUBE =====
@app.route('/youtube/search', methods=['POST'])
def youtube_search():
    try:
        data = request.json
        query = data.get('query', '')
        if not query:
            return jsonify({'ok': False, 'error': 'empty query'}), 400
        ydl_opts = {'quiet': True, 'no_warnings': True, 'extract_flat': True}
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            results = ydl.extract_info(f'ytsearch20:{query}', download=False)
        tracks = []
        for item in results.get('entries', []):
            tracks.append({
                'id': f'yt_{item["id"]}',
                'youtube_video_id': item['id'],
                'title': item.get('title', ''),
                'artist': item.get('uploader', ''),
                'duration': item.get('duration', 0),
                'cover_url': f'https://img.youtube.com/vi/{item["id"]}/maxresdefault.jpg',
                'source': 'youtube'
            })
        return jsonify({'ok': True, 'tracks': tracks})
    except Exception as e:
        log.error(f"YT search error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/youtube/stream', methods=['POST'])
def youtube_stream():
    try:
        data = request.json
        video_id = data.get('video_id', '')
        if not video_id:
            return jsonify({'ok': False, 'error': 'empty video_id'}), 400
        cached = _stream_cache.get(f'yt_{video_id}')
        if cached and cached['expires_at'] > time.time():
            return jsonify({'ok': True, 'url': cached['url']})
        ydl_opts = {'quiet': True, 'no_warnings': True, 'format': 'bestaudio/best'}
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f'https://www.youtube.com/watch?v={video_id}', download=False)
        url = info.get('url')
        if not url:
            return jsonify({'ok': False, 'error': 'no stream url'}), 500
        _stream_cache[f'yt_{video_id}'] = {'url': url, 'expires_at': time.time() + CACHE_TTL}
        return jsonify({'ok': True, 'url': url})
    except Exception as e:
        log.error(f"YT stream error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/youtube/lyrics', methods=['POST'])
def youtube_lyrics():
    try:
        data = request.json
        title = data.get('title', '')
        artist = data.get('artist', '')
        params = urllib.parse.urlencode({'track_name': title, 'artist_name': artist})
        url = f'https://lrclib.net/api/get?{params}'
        req = urllib.request.Request(url, headers={'User-Agent': 'KusCat/1.0'})
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read().decode())
        return jsonify({'ok': True, 'synced': result.get('syncedLyrics'), 'plain': result.get('plainLyrics')})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

# ===== SOUNDCLOUD =====
@app.route('/soundcloud/search', methods=['POST'])
def soundcloud_search():
    try:
        data = request.json
        query = data.get('query', '')
        if not query:
            return jsonify({'ok': False, 'error': 'empty query'}), 400
        params = urllib.parse.urlencode({
            'q': query,
            'client_id': SC_CLIENT_ID,
            'limit': 20,
            'offset': 0,
            'linked_partitioning': 1
        })
        url = f'https://api-v2.soundcloud.com/search?{params}'
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=10) as resp:
            results = json.loads(resp.read().decode())
        tracks = []
        for item in results.get('collection', []):
            if item.get('kind') != 'track':
                continue
            track_id = item.get('id')
            title = item.get('title', '')
            artist = item.get('user', {}).get('username', '')
            duration = item.get('duration', 0) // 1000
            artwork = item.get('artwork_url', '')
            if artwork and '-large' in artwork:
                artwork = artwork.replace('-large', '-t500x500')
            tracks.append({
                'id': f'sc_{track_id}',
                'soundcloud_track_id': str(track_id),
                'soundcloud_permalink': item.get('permalink_url', ''),
                'title': title,
                'artist': artist,
                'duration': duration,
                'cover_url': artwork,
                'source': 'soundcloud'
            })
        return jsonify({'ok': True, 'tracks': tracks})
    except Exception as e:
        log.error(f"SC search error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/soundcloud/stream', methods=['POST'])
def soundcloud_stream():
    try:
        data = request.json
        permalink = data.get('permalink', '')
        track_id = data.get('track_id', '')
        if not permalink and not track_id:
            return jsonify({'ok': False, 'error': 'empty permalink and track_id'}), 400
        cache_key = f'sc_{track_id or permalink}'
        cached = _stream_cache.get(cache_key)
        if cached and cached['expires_at'] > time.time():
            return jsonify({'ok': True, 'url': cached['url']})
        url_to_fetch = permalink if permalink else f'https://soundcloud.com/track/{track_id}'
        ydl_opts = {'quiet': True, 'no_warnings': True, 'format': 'bestaudio/best'}
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url_to_fetch, download=False)
        stream_url = info.get('url')
        if not stream_url:
            return jsonify({'ok': False, 'error': 'no stream url'}), 500
        _stream_cache[cache_key] = {'url': stream_url, 'expires_at': time.time() + CACHE_TTL}
        return jsonify({'ok': True, 'url': stream_url})
    except Exception as e:
        log.error(f"SC stream error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
