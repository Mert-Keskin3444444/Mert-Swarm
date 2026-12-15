/**
 * Yerel Yürütme Köprüsü — gerçek dosya sistemi/terminal işlemleri.
 *
 * Backend'den gelen local_exec_request'leri ana süreçte (Node entegrasyonu
 * olan taraf) yürütür. Renderer bu dosyayı HİÇ import etmez — sadece
 * preload.js köprüsüyle IPC ("local-exec") çağırır (bkz. CLAUDE.md §1b).
 */
const fs = require("fs");
const path = require("path");
const os = require("os");
const { execFile } = require("child_process");
const { assertAllowedPath } = require("./local_exec_guard");

const MAX_COMMAND_OUTPUT_BYTES = 10 * 1024 * 1024;
const COMMAND_TIMEOUT_MS = 2 * 60 * 1000;

function auditLogPath() {
  const dir = process.env.MERT_SWARM_AUDIT_DIR
    || path.join(os.homedir(), "AppData", "Roaming", "MertSwarm");
  return path.join(dir, "local-exec-audit.log");
}

function appendAuditLog(entry) {
  try {
    const logPath = auditLogPath();
    fs.mkdirSync(path.dirname(logPath), { recursive: true });
    fs.appendFileSync(logPath, JSON.stringify({ ts: new Date().toISOString(), ...entry }) + "\n");
  } catch (e) {
    console.error("[local-exec] audit log yazılamadı:", e.message);
  }
}

async function fsRead(reqPath) {
  const real = assertAllowedPath(reqPath);
  const content_b64 = fs.readFileSync(real).toString("base64");
  return { content_b64 };
}

async function fsWrite(reqPath, contentB64) {
  const real = assertAllowedPath(reqPath);
  fs.mkdirSync(path.dirname(real), { recursive: true });
  const buf = Buffer.from(contentB64 || "", "base64");
  fs.writeFileSync(real, buf);
  return { bytes_written: buf.length };
}

async function fsDelete(reqPath) {
  const real = assertAllowedPath(reqPath);
  fs.rmSync(real, { recursive: true, force: true });
  return {};
}

function runCommand(command, cwd) {
  return new Promise((resolve, reject) => {
    const workDir = cwd ? assertAllowedPath(cwd) : process.cwd();
    const shell = process.platform === "win32" ? "cmd.exe" : "/bin/sh";
    const shellArgs = process.platform === "win32" ? ["/d", "/s", "/c", command] : ["-c", command];
    execFile(shell, shellArgs, {
      cwd: workDir,
      timeout: COMMAND_TIMEOUT_MS,
      maxBuffer: MAX_COMMAND_OUTPUT_BYTES,
      windowsHide: true,
    }, (error, stdout, stderr) => {
      if (error && typeof error.code !== "number") {
        // execFile başlatılamadı (ör. ENOENT) ya da timeout/sinyal — gerçek
        // bir exit code yok, hatayı olduğu gibi yüzeye çıkar.
        reject(error);
        return;
      }
      resolve({ stdout: stdout || "", stderr: stderr || "", exit_code: error ? error.code : 0 });
    });
  });
}

/**
 * Tek giriş noktası: {op, path, content_b64, command, cwd} -> {ok, data} | {ok:false, error}
 * Her çağrı (başarılı/başarısız) audit log'a yazılır.
 */
async function executeLocal(request) {
  const { op } = request || {};
  try {
    let data;
    if (op === "fs_read") data = await fsRead(request.path);
    else if (op === "fs_write") data = await fsWrite(request.path, request.content_b64);
    else if (op === "fs_delete") data = await fsDelete(request.path);
    else if (op === "run_command") data = await runCommand(request.command, request.cwd);
    else throw new Error(`Bilinmeyen işlem: ${op}`);

    appendAuditLog({ op, path: request.path, command: request.command, cwd: request.cwd, ok: true });
    return { ok: true, data };
  } catch (e) {
    const error = e.message || String(e);
    appendAuditLog({ op, path: request.path, command: request.command, cwd: request.cwd, ok: false, error });
    return { ok: false, error };
  }
}

module.exports = { executeLocal, auditLogPath, appendAuditLog };
