const test = require("node:test");
const assert = require("node:assert/strict");
const https = require("https");
const { EventEmitter } = require("events");
const { ensurePodRunning, createPod } = require("../src/main/runpod_manager");

/**
 * https.request'i, gönderilen GraphQL sorgusuna göre yanıt veren sahte bir
 * implementasyonla değiştirir — gerçek ağ çağrısı yapılmaz.
 */
function mockHttps(responder) {
  return (_options, callback) => {
    const req = new EventEmitter();
    req.write = (body) => {
      req._body = body;
    };
    req.end = () => {
      const res = new EventEmitter();
      callback(res);
      const parsed = JSON.parse(req._body);
      const result = responder(parsed);
      process.nextTick(() => {
        res.emit("data", JSON.stringify(result));
        res.emit("end");
      });
    };
    return req;
  };
}

test("ensurePodRunning: GPU yetersiz hatasında eski EXITED pod SİLİNMEZ (CLAUDE.md #2.4), sadece yenisi açılır", async (t) => {
  const calls = [];
  t.mock.method(
    https,
    "request",
    mockHttps(({ query }) => {
      if (query.includes("myself")) {
        calls.push("listPods");
        return {
          data: {
            myself: {
              pods: [{ id: "old-pod", name: "mert-swarm", desiredStatus: "EXITED" }],
            },
          },
        };
      }
      if (query.includes("podResume")) {
        calls.push("startPod");
        return { errors: [{ message: "insufficient capacity for GPU type" }] };
      }
      if (query.includes("podTerminate")) {
        calls.push("terminatePod");
        return { data: { podTerminate: true } };
      }
      if (query.includes("podFindAndDeployOnDemand")) {
        calls.push("createPod");
        return {
          data: { podFindAndDeployOnDemand: { id: "new-pod", desiredStatus: "RUNNING" } },
        };
      }
      throw new Error(`beklenmeyen sorgu: ${query}`);
    })
  );

  const statuses = [];
  const podId = await ensurePodRunning("fake-key", "vol-1", "bash baslat.sh", (s) =>
    statuses.push(s)
  );

  assert.equal(podId, "new-pod");
  assert.ok(
    !calls.includes("terminatePod"),
    "eski EXITED pod terminatePod ile silinmemeli — kapalı ($0) bırakılmalı"
  );
  assert.ok(calls.includes("createPod"), "aynı volume ile yeni pod açılmalı");
  assert.ok(
    statuses.some((s) => s.includes("kapalı")),
    "durum mesajı eski podun kapalı bırakıldığını açıkça belirtmeli"
  );
});

test("createPod: PodFindAndDeployOnDemandInput RunPod'un kabul ettiği alanları gönderir (canlı A40 testi bug raporu)", async (t) => {
  let sentInput = null;
  t.mock.method(
    https,
    "request",
    mockHttps(({ variables }) => {
      sentInput = variables.input;
      return { data: { podFindAndDeployOnDemand: { id: "new-pod", desiredStatus: "RUNNING" } } };
    })
  );

  await createPod("fake-key", { volumeId: "esp5gmxb9r", startCmd: "/workspace/mert-swarm/runpod/baslat.sh" });

  assert.equal(sentInput.networkVolumeId, "esp5gmxb9r", "volumeId değil networkVolumeId kullanılmalı");
  assert.equal(sentInput.volumeMountPath, "/workspace");
  assert.equal(sentInput.volumeInGb, 0, "600GB kalıcı network volume zaten bağlı, ayrı ephemeral volume istenmemeli");
  assert.equal(sentInput.gpuCount, 1);
  assert.equal(sentInput.dataCenterId, "CA-MTL-1");
  assert.equal(sentInput.volumeId, undefined, "geçersiz volumeId alanı artık gönderilmemeli");
  assert.equal(sentInput.containerStartCommand, undefined, "geçersiz containerStartCommand alanı artık gönderilmemeli");
  assert.equal(
    sentInput.dockerArgs,
    "bash -c '[ -f /workspace/mert-swarm/runpod/baslat.sh ] || git clone https://github.com/Mert-Keskin3444444/Mert-Swarm.git /workspace/mert-swarm; exec bash /workspace/mert-swarm/runpod/baslat.sh'"
  );
});

test("createPod: dockerArgs executable bit gerektirmez (exec bash <path>, bash -c '<path>' değil — crash-loop fix)", async (t) => {
  let sentInput = null;
  t.mock.method(
    https,
    "request",
    mockHttps(({ variables }) => {
      sentInput = variables.input;
      return { data: { podFindAndDeployOnDemand: { id: "new-pod", desiredStatus: "RUNNING" } } };
    })
  );

  await createPod("fake-key", { volumeId: "esp5gmxb9r", startCmd: "/workspace/mert-swarm/runpod/baslat.sh" });

  assert.ok(
    sentInput.dockerArgs.includes("exec bash /workspace/mert-swarm/runpod/baslat.sh"),
    "dosya 'bash -c <path>' ile değil 'exec bash <path>' ile çalıştırılmalı (chmod +x gerekmez)"
  );
  assert.ok(
    sentInput.dockerArgs.includes("git clone https://github.com/Mert-Keskin3444444/Mert-Swarm.git"),
    "dosya yoksa (boş volume) repo otomatik klonlanmalı"
  );
});

test("createPod: backendApiKey verilirse MERT_SWARM_API_KEY env olarak gönderilir, startSsh açık ve 22/tcp port listesinde (sıfır-ayar 401 çözümü + canlı teşhis)", async (t) => {
  let sentInput = null;
  t.mock.method(
    https,
    "request",
    mockHttps(({ variables }) => {
      sentInput = variables.input;
      return { data: { podFindAndDeployOnDemand: { id: "new-pod", desiredStatus: "RUNNING" } } };
    })
  );

  await createPod("fake-key", {
    volumeId: "esp5gmxb9r",
    startCmd: "/workspace/mert-swarm/runpod/baslat.sh",
    backendApiKey: "deadbeef",
  });

  assert.deepEqual(sentInput.env, [{ key: "MERT_SWARM_API_KEY", value: "deadbeef" }]);
  assert.equal(sentInput.startSsh, true);
  assert.ok(sentInput.ports.includes("22/tcp"), "SSH teşhisi için 22/tcp port listesinde olmalı");
});

test("createPod: backendApiKey verilmezse env boş dizi olarak gönderilir (geriye dönük uyum)", async (t) => {
  let sentInput = null;
  t.mock.method(
    https,
    "request",
    mockHttps(({ variables }) => {
      sentInput = variables.input;
      return { data: { podFindAndDeployOnDemand: { id: "new-pod", desiredStatus: "RUNNING" } } };
    })
  );

  await createPod("fake-key", { volumeId: "esp5gmxb9r", startCmd: "/workspace/mert-swarm/runpod/baslat.sh" });

  assert.deepEqual(sentInput.env, []);
});

test("ensurePodRunning: pod zaten RUNNING ise hiçbir şey başlatılmaz/silinmez", async (t) => {
  const calls = [];
  t.mock.method(
    https,
    "request",
    mockHttps(({ query }) => {
      calls.push(query.includes("myself") ? "listPods" : "diger");
      return {
        data: {
          myself: {
            pods: [{ id: "running-pod", name: "mert-swarm", desiredStatus: "RUNNING" }],
          },
        },
      };
    })
  );

  const podId = await ensurePodRunning("fake-key", "vol-1", "bash baslat.sh", () => {});
  assert.equal(podId, "running-pod");
  assert.deepEqual(calls, ["listPods"]);
});
