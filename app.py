from flask import Flask, request, jsonify, send_file, send_from_directory
from flask_cors import CORS
from spleeter.separator import Separator
import os
import tempfile
import uuid
from pathlib import Path
import shutil # Import necessario per cleanup
import psutil # Per monitorare memoria e risorse
import gc # Per garbage collection esplicita

app = Flask(__name__, static_folder='frontend', static_url_path='')
CORS(app)  # Permette richieste dal browser

# Configurazione timeout per richieste lunghe (Spleeter)
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100 MB max

# Dizionario per tracciare job attivi (per keep-alive)
active_jobs = {}

# Dichiariamo la variabile globalmente, ma l'inizializzazione pesante è nel blocco if __name__
separator = None

# Cartella temporanea
TEMP_DIR = Path("temp")
TEMP_DIR.mkdir(exist_ok=True)

def log_system_resources(stage):
    """Monitora e logga l'utilizzo di memoria e CPU"""
    try:
        process = psutil.Process()
        memory_info = process.memory_info()
        memory_mb = memory_info.rss / 1024 / 1024
        cpu_percent = process.cpu_percent(interval=0.1)

        system_memory = psutil.virtual_memory()
        system_memory_available_mb = system_memory.available / 1024 / 1024
        system_memory_percent = system_memory.percent

        print(f"📊 [{stage}] Risorse di sistema:")
        print(f"   🧠 Memoria Processo: {memory_mb:.1f} MB")
        print(f"   💻 CPU Processo: {cpu_percent:.1f}%")
        print(f"   💾 Memoria Sistema Disponibile: {system_memory_available_mb:.1f} MB ({100-system_memory_percent:.1f}% libera)")

        # Avviso se la memoria disponibile è bassa
        if system_memory_available_mb < 500:
            print(f"   ⚠️  ATTENZIONE: Memoria sistema bassa! Potrebbe causare crash.")

    except Exception as e:
        print(f"   ⚠️  Impossibile monitorare risorse: {str(e)}")

@app.route('/')
def serve_index():
    """Serve la pagina principale del frontend"""
    import datetime
    print(f"📄 Serving index.html at {datetime.datetime.now().strftime('%H:%M:%S')}")
    response = send_from_directory('frontend', 'index.html')
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, post-check=0, pre-check=0, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '-1'
    response.headers['Last-Modified'] = 'Mon, 01 Jan 1990 00:00:00 GMT'
    print(f"✅ index.html sent with no-cache headers")
    return response

@app.route('/health', methods=['GET'])
def health():
    """Check se il server è online"""
    return jsonify({"status": "ok", "message": "Backend attivo!"})

@app.route('/job-status/<job_id>', methods=['GET'])
def job_status(job_id):
    """Verifica lo stato di un job in corso (keep-alive)"""
    if job_id in active_jobs:
        return jsonify({
            "status": "processing",
            "message": f"Job {job_id} in elaborazione",
            "elapsed": active_jobs[job_id]
        })
    else:
        return jsonify({
            "status": "unknown",
            "message": f"Job {job_id} non trovato"
        }), 404

@app.route('/separate', methods=['POST'])
def separate_stems():
    """Separa stems da MP3"""
    print("\n" + "="*60)
    print("🎵 NUOVA RICHIESTA SEPARAZIONE STEMS")
    print("="*60)

    # Log risorse iniziali
    log_system_resources("Inizio richiesta")

    # 1. Controllo inizializzazione Spleeter
    if separator is None:
        print("❌ ERRORE: Spleeter non inizializzato!")
        return jsonify({"error": "Il server si sta ancora inizializzando. Riprova tra un minuto."}), 503

    try:
        # 2. Ricevi file e controllo presenza
        print("📥 Controllo file ricevuto...")
        if 'audio' not in request.files:
            print("❌ ERRORE: Nessun file 'audio' nella richiesta")
            return jsonify({"error": "Nessun file audio ricevuto. Assicurati che il campo sia 'audio'."}), 400

        audio_file = request.files['audio']
        print(f"✅ File ricevuto: {audio_file.filename}")
        
        # 3. Preparazione cartella di lavoro
        job_id = str(uuid.uuid4())
        job_dir = TEMP_DIR / job_id
        job_dir.mkdir(exist_ok=True)
        print(f"📁 Job ID: {job_id}")
        print(f"📂 Cartella temporanea: {job_dir}")

        # Registra job attivo
        import time
        active_jobs[job_id] = time.time()

        # 4. Salva file input
        original_filename = audio_file.filename or "input_file.mp3"
        temp_input_path = job_dir / "input_file.mp3"

        print(f"💾 Salvataggio file in: {temp_input_path}")
        audio_file.save(str(temp_input_path))
        print(f"✅ File salvato correttamente")

        # Log risorse dopo salvataggio file
        log_system_resources("Dopo salvataggio file")

        print(f"\n🔧 INIZIO SEPARAZIONE STEMS")
        print(f"📄 File: {original_filename}")
        print(f"⏱️  Tempo stimato: 60-120 secondi")
        print(f"🔄 NON INTERROMPERE IL PROCESSO...\n")

        # 5. Separa stems (ci mette 30-120 secondi)
        import time
        import sys
        start_time = time.time()

        print("🔄 Chiamata a Spleeter.separate_to_file()...")
        log_system_resources("Prima di Spleeter")
        sys.stdout.flush()  # Forza output immediato

        try:
            separator.separate_to_file(
                str(temp_input_path),
                str(job_dir),
                codec='mp3',
                bitrate='192k'
            )
        except Exception as sep_error:
            print(f"❌ Errore durante Spleeter.separate_to_file():")
            print(f"   Tipo: {type(sep_error).__name__}")
            print(f"   Messaggio: {str(sep_error)}")
            log_system_resources("Durante errore Spleeter")
            raise

        elapsed_time = time.time() - start_time
        print(f"\n✅ SEPARAZIONE COMPLETATA in {elapsed_time:.1f} secondi!")
        log_system_resources("Dopo Spleeter")
        sys.stdout.flush()

        # Forza garbage collection per liberare memoria
        gc.collect()
        print("🗑️  Garbage collection eseguita")
        
        # Spleeter crea una sottocartella basata sul nome del file input (senza estensione)
        # Se l'input è 'input_file.mp3', la cartella è 'input_file'
        stems_dir_name = temp_input_path.stem
        
        # Verifica che i file siano stati creati
        stems_dir = job_dir / stems_dir_name
        print(f"\n🔍 Verifica file generati in: {stems_dir}")

        required_files = ['vocals.mp3', 'drums.mp3', 'bass.mp3', 'other.mp3']
        for file in required_files:
            file_path = stems_dir / file
            if file_path.exists():
                print(f"  ✅ {file}: {file_path.stat().st_size / 1024:.1f} KB")
            else:
                print(f"  ❌ {file}: NON TROVATO!")

        stems = {
            "vocals": f"/download/{job_id}/{stems_dir_name}/vocals.mp3",
            "drums": f"/download/{job_id}/{stems_dir_name}/drums.mp3",
            "bass": f"/download/{job_id}/{stems_dir_name}/bass.mp3",
            "other": f"/download/{job_id}/{stems_dir_name}/other.mp3",
            "job_id": job_id,
            "cleanup_url": f"/cleanup/{job_id}"
        }

        print(f"\n📤 Invio risposta JSON al client...")
        print(f"✅ PROCESSO COMPLETATO! Job ID: {job_id}")
        print("="*60 + "\n")

        # Rimuovi job da active_jobs
        if job_id in active_jobs:
            del active_jobs[job_id]

        return jsonify(stems)

    except Exception as e:
        print(f"\n❌❌❌ ERRORE CRITICO ❌❌❌")
        print(f"Tipo errore: {type(e).__name__}")
        print(f"Messaggio: {str(e)}")
        import traceback
        print(f"Traceback completo:\n{traceback.format_exc()}")
        print("="*60 + "\n")

        # Esegui la pulizia in caso di errore
        if 'job_dir' in locals() and job_dir.exists():
            print(f"🗑️  Pulizia cartella temporanea: {job_dir}")
            shutil.rmtree(job_dir)

        # Rimuovi job da active_jobs
        if 'job_id' in locals() and job_id in active_jobs:
            del active_jobs[job_id]

        return jsonify({"error": "Errore interno del server durante Spleeter.", "details": str(e)}), 500

@app.route('/download/<job_id>/<path:filename>', methods=['GET'])
def download_stem(job_id, filename):
    """Scarica un singolo stem"""
    try:
        # Aggiungo il prefisso della sottocartella creata da Spleeter
        # Se il filename è 'input/vocals.mp3', file_path sarà 'temp/job_id/input/vocals.mp3'
        file_path = TEMP_DIR / job_id / filename
        
        if not file_path.exists():
            return jsonify({"error": "File non trovato"}), 404
        
        return send_file(str(file_path), as_attachment=True)
        
    except Exception as e:
        print(f"❌ Errore durante il download: {str(e)}")
        return jsonify({"error": str(e)}), 500

@app.route('/cleanup/<job_id>', methods=['DELETE'])
def cleanup_job(job_id):
    """Elimina file temporanei"""
    try:
        job_dir = TEMP_DIR / job_id
        
        # Aggiungo l'import di shutil (necessario per rmtree)
        import shutil
        
        if job_dir.exists():
            shutil.rmtree(job_dir)
            return jsonify({"message": f"Pulizia completata per Job ID: {job_id}"})
        
        return jsonify({"message": f"Nessun file da pulire trovato per Job ID: {job_id}"})
        
    except Exception as e:
        print(f"❌ Errore durante la pulizia: {str(e)}")
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    # Blocco protetto per evitare l'errore RuntimeError su Windows
    
    print("=" * 50)
    print("🚀 SPX Backend Server")
    print("=" * 50)
    
    # Inizializzazione Spleeter qui
    print("🎵 Caricamento Spleeter... (questo è il passaggio più lungo)")
    # 'global separator' non è necessario se lo assegni direttamente qui
    separator = Separator('spleeter:4stems')
    print("✅ Spleeter pronto!")
    
    print("📍 URL: http://localhost:5000")
    print("🔗 Health check: http://localhost:5000/health")
    print("=" * 50)
    
    # Avvia il server Flask
    # threaded=True permette di gestire richieste lunghe senza bloccare
    # use_reloader=False evita riavvii automatici durante elaborazioni lunghe
    print("⚠️  NOTA: Le richieste di separazione stems possono richiedere 2-5 minuti")
    print("    Non chiudere questa finestra durante l'elaborazione!")
    print("=" * 50)

    # Debug disabilitato per evitare timeout e riavvii automatici
    app.run(host='0.0.0.0', port=5000, debug=False, threaded=True, use_reloader=False)