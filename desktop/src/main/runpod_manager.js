/**
 * RunPod GraphQL API yöneticisi.
 * Pod başlat / durdur / sil / yeniden-aç işlemlerini yapar.
 * Tüm işlemler main process'te çalışır — renderer hiç token görmez.
 */
const https = require("https");

const GQL_URL = "https://api.runpod.io/graphql";

function gqlRequest(apiKey, query, variables = {}) {
  return new Promise((resolve, reject) => {
    const body = JSON.stringify({ query, variables });
    const req = https.request(
      {
        hostname: "api.runpod.io",
        path: "/graphql",
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Content-Length": Buffer.byteLength(body),
          Authorization: `Bearer ${apiKey}`,
        },
      },
      (res) => {
        let data = "";
        res.on("data", (d) => (data += d));
        res.on("end", () => {
          // Canlı testte "Cannot read properties of undefined (reading
          // 'myself')" hatası yakalandı: RunPod API gateway rate-limit/auth
          // hatalarında GraphQL spesifikasyonundaki {errors:[...]} yerine
          // tekil {error: "..."} ya da boş/HTTP hata gövdesi döndürebiliyor.
          // Eski kod sadece json.errors (çoğul) kontrol ediyordu, bu durumda
          // hiçbir reject tetiklenmeden json.data (undefined) resolve
          // ediliyordu — çağıran taraf (listPods vb.) undefined.myself ile
          // çöküyordu. Artık hem HTTP status hem her iki hata şekli hem de
          // data alanının gerçekten var olup olmadığı kontrol ediliyor.
          let json;
          try {
            json = JSON.parse(data);
          } catch (e) {
            reject(new Error(`RunPod API geçersiz yanıt döndürdü (HTTP ${res.statusCode}): ${data.slice(0, 200)}`));
            return;
          }
          if (json.errors && json.errors.length) {
            reject(new Error(json.errors[0]?.message || "RunPod API GraphQL hatası döndürdü."));
            return;
          }
          if (json.error) {
            reject(new Error(typeof json.error === "string" ? json.error : JSON.stringify(json.error)));
            return;
          }
          if (res.statusCode < 200 || res.statusCode >= 300) {
            reject(new Error(`RunPod API hata döndürdü (HTTP ${res.statusCode}): ${data.slice(0, 200)}`));
            return;
          }
          if (json.data === undefined) {
            reject(new Error(`RunPod API beklenmeyen yanıt döndürdü (data alanı yok): ${data.slice(0, 200)}`));
            return;
          }
          resolve(json.data);
        });
      }
    );
    req.on("error", reject);
    req.write(body);
    req.end();
  });
}

/** Hesaptaki tüm pod'ları listele */
async function listPods(apiKey) {
  const data = await gqlRequest(apiKey, `
    query { myself { pods {
      id name desiredStatus runtime { uptimeInSeconds gpus { id gpuUtilPercent } }
    } } }
  `);
  if (!data?.myself) {
    throw new Error("RunPod API hesap bilgisi döndürmedi — API Key geçerli mi kontrol edin.");
  }
  return data.myself.pods;
}

/** Pod durumu: RUNNING / EXITED */
async function getPodStatus(apiKey, podId) {
  const data = await gqlRequest(apiKey, `
    query($id: String!) { pod(input: { podId: $id }) {
      id desiredStatus runtime { uptimeInSeconds }
    } }
  `, { id: podId });
  return data.pod;
}

/**
 * Belirli bir hata mesajı "GPU/host kapasitesi yetersiz" anlamına mı
 * geliyor? Canlı testte RunPod bu durumu birden fazla farklı metinle
 * bildirdi — "insufficient"/"capacity" (eski bulgu) ve ayrıca
 * "There are not enough free GPUs on the host machine to start this
 * pod." (yeni bulgu, eski metinle eşleşmiyordu — podResume bu mesajı
 * verince eski kod throw err ile direkt çöküyor, eski podId'yi asla
 * düşürmeyip sonsuza kadar aynı dolu host'u resume etmeye çalışıyordu).
 */
function isGpuCapacityError(message) {
  const m = (message || "").toLowerCase();
  return m.includes("insufficient")
    || m.includes("capacity")
    || m.includes("not enough")
    || m.includes("no longer any instances available")
    || m.includes("host machine");
}

/** Pod'u başlat (EXITED → RUNNING) */
async function startPod(apiKey, podId) {
  const data = await gqlRequest(apiKey, `
    mutation($id: String!, $gpuCount: Int!) {
      podResume(input: { podId: $id, gpuCount: $gpuCount }) {
        id desiredStatus
      }
    }
  `, { id: podId, gpuCount: 1 });
  return data.podResume;
}

/** Pod'u durdur (RUNNING → EXITED, $0/saat) */
async function stopPod(apiKey, podId) {
  const data = await gqlRequest(apiKey, `
    mutation($id: String!) { podStop(input: { podId: $id }) { id desiredStatus } }
  `, { id: podId });
  return data.podStop;
}

/** Pod'u tamamen sil */
async function terminatePod(apiKey, podId) {
  const data = await gqlRequest(apiKey, `
    mutation($id: String!) { podTerminate(input: { podId: $id }) }
  `, { id: podId });
  return data.podTerminate;
}

/**
 * Yeni A40 pod aç (kalıcı volume ile).
 *
 * Canlı testte RunPod GraphQL şu hatayla reddetti: "Field \"volumeId\" is
 * not defined by type \"PodFindAndDeployOnDemandInput\". Did you mean
 * \"volumeInGb\" or \"volumeKey\"?" — `PodFindAndDeployOnDemandInput`
 * kalıcı network volume'ü `volumeId` değil `networkVolumeId` + bir mount
 * path (`volumeMountPath`) ile alıyor; `containerStartCommand` de bu
 * input tipinde yok, başlatma komutu `dockerArgs` ile gönderiliyor.
 * `volumeInGb` (ayrı, ephemeral volume boyutu) burada 0 — zaten 600GB'lık
 * kalıcı network volume (`esp5gmxb9r`) bağlanıyor, ikinci bir ephemeral
 * volume istenmiyor.
 *
 * @param {string} volumeId  - esp5gmxb9r (kalıcı network volume)
 * @param {string} startCmd  - /workspace/mert-swarm/runpod/baslat.sh
 */
async function createPod(apiKey, { volumeId, startCmd, ports = "7779/http,22/tcp", backendApiKey }) {
  const data = await gqlRequest(apiKey, `
    mutation($input: PodFindAndDeployOnDemandInput!) {
      podFindAndDeployOnDemand(input: $input) {
        id name desiredStatus
      }
    }
  `, {
    input: {
      name: "mert-swarm",
      imageName: "runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04",
      gpuTypeId: "NVIDIA A40",
      gpuCount: 1,
      cloudType: "SECURE",
      dataCenterId: "CA-MTL-1",
      // Canlı A40 teşhisi için SSH açık — ayrıca exec-pod/manuel log takibi
      // artık 22/tcp üzerinden de mümkün (7779/http backend portuna ek).
      startSsh: true,
      ports,
      networkVolumeId: volumeId,
      volumeMountPath: "/workspace",
      containerDiskInGb: 50,
      volumeInGb: 0,
      minVcpuCount: 4,
      minMemoryInGb: 16,
      // Canlı testte container ~10sn'de bir crash-loop yaptı (VRAM %0):
      // `bash -c '<startCmd>'` dosyayı doğrudan çalıştırmaya çalışıyordu,
      // executable bit yoksa (veya dosya volume'de hiç yoksa) "Permission
      // denied" ile anında çıkıyordu. `exec bash <path>` dosyayı bash'e
      // argüman olarak verir — executable bit hiç gerekmez. Dosya yoksa
      // (ilk pod açılışı, boş volume) önce repoyu klonlar.
      dockerArgs: `bash -c '[ -f ${startCmd} ] || git clone https://github.com/Mert-Keskin3444444/Mert-Swarm.git /workspace/mert-swarm; exec bash ${startCmd}'`,
      // Masaüstü istemci ile backend'in MERT_SWARM_API_KEY'i HER ZAMAN
      // eşleşsin diye (sıfır-ayar 401 çözümü), Electron'un ürettiği/kayıtlı
      // anahtar pod ortamına env olarak gönderilir. baslat.sh tarafı bunu
      // .env'deki eski anahtarın önüne alacak şekilde H4 kapsamında ele alınıyor.
      env: backendApiKey ? [{ key: "MERT_SWARM_API_KEY", value: backendApiKey }] : [],
    },
  });
  return data.podFindAndDeployOnDemand;
}

/**
 * createPod'u GPU kapasite hatalarına karşı sınırlı sayıda, artan
 * aralıklarla tekrar dener. Canlı testte ("Bu makine podunuzu dağıtmak
 * için gerekli kaynaklara sahip değil") görüldü: `createPod` tek seferlik
 * çağrılıyordu — ilk `startPod` kapasite hatası alıp bu fonksiyon devreye
 * girdiğinde `createPod`'un KENDİSİ de aynı hatayı alırsa hiç tekrar
 * denemeden kullanıcıya ham hata gösteriliyordu. Oysa RunPod'da kapasite
 * dakikalar içinde boşalabiliyor (aynı gün içinde canlı olarak
 * gözlemlendi) — bu yüzden "imkansız" değil, otonom bir yeniden deneme
 * mimarisi yeterli (CTO anayasası madde 3).
 */
const CAPACITY_RETRY_DELAYS_MS = [15000, 30000, 60000, 60000, 60000];

async function createPodWithRetry(apiKey, opts, onStatus, delaysMs = CAPACITY_RETRY_DELAYS_MS) {
  for (let attempt = 0; ; attempt++) {
    try {
      return await createPod(apiKey, opts);
    } catch (err) {
      if (!isGpuCapacityError(err.message) || attempt >= delaysMs.length) {
        throw err;
      }
      const waitSec = delaysMs[attempt] / 1000;
      onStatus(`GPU kapasitesi dolu (deneme ${attempt + 1}/${delaysMs.length + 1}) — ${waitSec}sn sonra tekrar denenecek…`);
      await new Promise((r) => setTimeout(r, delaysMs[attempt]));
    }
  }
}

/**
 * Ana mantık: exe açılınca çağrılır.
 * 1. Mevcut pod'u bul
 * 2. EXITED ise başlat
 * 3. GPU yoksa eski pod'u sil + yeni aç
 * 4. Pod ID'sini kaydet (config'e)
 */
async function ensurePodRunning(apiKey, volumeId, startCmd, onStatus, backendApiKey) {
  onStatus("Pod durumu kontrol ediliyor…");
  const pods = await listPods(apiKey);
  const existing = pods.find(
    (p) => p.name === "mert-swarm" || p.id === volumeId
  );

  if (existing) {
    if (existing.desiredStatus === "RUNNING") {
      onStatus("Pod zaten çalışıyor.");
      return existing.id;
    }
    // EXITED → başlat
    onStatus("Pod başlatılıyor…");
    try {
      await startPod(apiKey, existing.id);
      return existing.id;
    } catch (err) {
      if (isGpuCapacityError(err.message)) {
        // CLAUDE.md #2.4 (RunPod Maliyet Anayasası): "EXITED pod 'GPU yok'
        // hatası alınırsa eski EXITED podu SİLMEYE ÇALIŞMA — kapalı ($0)
        // bırak, aynı volume ile yeni A40 aç." Eski kod burada terminatePod()
        // çağırıyordu — bu kurala doğrudan aykırıydı. Eski pod EXITED ($0)
        // olarak bırakılır, AYNI kalıcı volume (esp5gmxb9r) ve AYNI bölge
        // (CA-MTL-1) ile — asla yeni bir bölgede/volume'de değil — sadece
        // boş bir A40'ı olan yeni bir host'ta yeni bir pod açılır. Eski
        // podId burada hiç dönülmediği için main.js tarafında cfg.podId
        // otomatik olarak yeni pod'un id'siyle değiştirilir (eski, dolu
        // host'taki pod'a bir daha asla resume denenmez).
        onStatus("GPU yetersiz (host dolu) — eski pod kapalı ($0) bırakılıyor, aynı volume+bölgede boş host aranıyor…");
        const newPod = await createPodWithRetry(apiKey, { volumeId, startCmd, backendApiKey }, onStatus);
        onStatus(`Yeni pod açıldı: ${newPod.id}`);
        return newPod.id;
      }
      throw err;
    }
  } else {
    // Hiç pod yok
    onStatus("Pod bulunamadı — yeni A40 açılıyor…");
    const newPod = await createPodWithRetry(apiKey, { volumeId, startCmd, backendApiKey }, onStatus);
    onStatus(`Pod açıldı: ${newPod.id}`);
    return newPod.id;
  }
}

module.exports = { ensurePodRunning, stopPod, getPodStatus, listPods, createPod, createPodWithRetry, isGpuCapacityError };
