const test = require("node:test");
const assert = require("node:assert/strict");
const https = require("https");
const { EventEmitter } = require("events");
const { ensurePodRunning, createPod, createPodWithRetry, listPods, isGpuCapacityError } = require("../src/main/runpod_manager");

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
      // responder normalde JSON.stringify edilecek bir obje döner (statusCode
      // 200 varsayılır). Hata senaryolarını da test edebilmek için {__raw,
      // __statusCode} şekilli özel bir sonuç da döndürebilir.
      res.statusCode = result && result.__statusCode !== undefined ? result.__statusCode : 200;
      const bodyText = result && result.__raw !== undefined ? result.__raw : JSON.stringify(result);
      process.nextTick(() => {
        res.emit("data", bodyText);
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

test("ensurePodRunning: 'There are not enough free GPUs on the host machine to start this pod.' (canlı A40 bulgusu — eski 'insufficient'/'capacity' metniyle eşleşmiyordu) de aynı volume+bölgede yeni pod açtırır", async (t) => {
  const calls = [];
  t.mock.method(
    https,
    "request",
    mockHttps(({ query, variables }) => {
      if (query.includes("myself")) {
        calls.push("listPods");
        return {
          data: {
            myself: {
              pods: [{ id: "dolu-host-pod", name: "mert-swarm", desiredStatus: "EXITED" }],
            },
          },
        };
      }
      if (query.includes("podResume")) {
        calls.push("startPod");
        return { errors: [{ message: "There are not enough free GPUs on the host machine to start this pod." }] };
      }
      if (query.includes("podFindAndDeployOnDemand")) {
        calls.push("createPod");
        // Aynı volume (esp5gmxb9r) ve aynı bölgeyle (CA-MTL-1) çağrıldığını doğrula.
        assert.equal(variables.input.networkVolumeId, "esp5gmxb9r");
        assert.equal(variables.input.dataCenterId, "CA-MTL-1");
        return {
          data: { podFindAndDeployOnDemand: { id: "yeni-bos-host-pod", desiredStatus: "RUNNING" } },
        };
      }
      throw new Error(`beklenmeyen sorgu: ${query}`);
    })
  );

  const podId = await ensurePodRunning("fake-key", "esp5gmxb9r", "bash baslat.sh", () => {});

  assert.equal(podId, "yeni-bos-host-pod", "eski dolu host'taki pod'a bir daha asla resume denenmemeli, yeni boş host'ta pod açılmalı");
  assert.ok(!calls.includes("terminatePod"));
  assert.ok(calls.includes("createPod"));
});

test("createPodWithRetry: createPod kendisi de kapasite hatası alırsa tekrar denenir (canlı bulgu — 'bu makine podunuzu dağıtmak için gerekli kaynaklara sahip değil' hiç tekrar denenmeden kullanıcıya düz hata olarak gösteriliyordu)", async (t) => {
  let callCount = 0;
  t.mock.method(
    https,
    "request",
    mockHttps(({ query }) => {
      if (query.includes("podFindAndDeployOnDemand")) {
        callCount++;
        if (callCount < 3) {
          return { errors: [{ message: "There are not enough free GPUs on the host machine to start this pod." }] };
        }
        return { data: { podFindAndDeployOnDemand: { id: "sonunda-bos-host", desiredStatus: "RUNNING" } } };
      }
      throw new Error(`beklenmeyen sorgu: ${query}`);
    })
  );

  const statuses = [];
  const pod = await createPodWithRetry(
    "fake-key",
    { volumeId: "esp5gmxb9r", startCmd: "/workspace/mert-swarm/runpod/baslat.sh" },
    (s) => statuses.push(s),
    [1, 1, 1] // testte gerçek 15-60sn beklemek yerine milisaniyeler
  );

  assert.equal(callCount, 3, "ilk 2 deneme kapasite hatası almalı, 3.'de başarılı olmalı");
  assert.equal(pod.id, "sonunda-bos-host");
  assert.ok(statuses.some((s) => s.includes("tekrar denenecek")), "kullanıcıya tekrar deneneceği bildirilmeli");
});

test("createPodWithRetry: deneme hakkı tükenirse son hatayı fırlatır (sonsuza kadar denemez)", async (t) => {
  t.mock.method(
    https,
    "request",
    mockHttps(({ query }) => {
      if (query.includes("podFindAndDeployOnDemand")) {
        return { errors: [{ message: "insufficient capacity for GPU type" }] };
      }
      throw new Error(`beklenmeyen sorgu: ${query}`);
    })
  );

  await assert.rejects(
    () =>
      createPodWithRetry(
        "fake-key",
        { volumeId: "esp5gmxb9r", startCmd: "/workspace/mert-swarm/runpod/baslat.sh" },
        () => {},
        [1, 1] // 2 deneme hakkı tükenince (toplam 3 çağrı) pes etmeli
      ),
    /insufficient capacity/
  );
});

test("createPodWithRetry: kapasite dışı bir hata (ör. geçersiz API key) hiç tekrar denenmeden hemen fırlatılır", async (t) => {
  let callCount = 0;
  t.mock.method(
    https,
    "request",
    mockHttps(({ query }) => {
      if (query.includes("podFindAndDeployOnDemand")) {
        callCount++;
        return { errors: [{ message: "Invalid API key." }] };
      }
      throw new Error(`beklenmeyen sorgu: ${query}`);
    })
  );

  await assert.rejects(
    () =>
      createPodWithRetry(
        "fake-key",
        { volumeId: "esp5gmxb9r", startCmd: "/workspace/mert-swarm/runpod/baslat.sh" },
        () => {},
        [1, 1, 1]
      ),
    /Invalid API key/
  );
  assert.equal(callCount, 1, "kapasite dışı hatada hiç tekrar denenmemeli");
});

test("isGpuCapacityError: RunPod'un farklı kapasite hata metinlerinin hepsini tanır", () => {
  assert.ok(isGpuCapacityError("There are not enough free GPUs on the host machine to start this pod."));
  assert.ok(isGpuCapacityError("insufficient capacity for GPU type"));
  assert.ok(isGpuCapacityError("No longer any instances available with this pod's specifications."));
  assert.ok(!isGpuCapacityError("Invalid API key."));
  assert.ok(!isGpuCapacityError(undefined));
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

test("listPods: RunPod gateway tekil {error: ...} ile (GraphQL {errors:[...]} değil) döndüğünde anlaşılır bir hata fırlatılır (canlı A40 'Cannot read properties of undefined (reading myself)' bug raporu)", async (t) => {
  t.mock.method(
    https,
    "request",
    mockHttps(() => ({ __statusCode: 401, error: "Unauthorized" }))
  );

  await assert.rejects(
    () => listPods("fake-key"),
    (err) => {
      assert.match(err.message, /Unauthorized/);
      return true;
    }
  );
});

test("listPods: HTTP hata kodu + gövdede ne 'errors' ne 'error' ne 'data' varsa anlaşılır bir hata fırlatılır (undefined.myself çökmesi önlenir)", async (t) => {
  t.mock.method(
    https,
    "request",
    mockHttps(() => ({ __statusCode: 429, __raw: "Too Many Requests" }))
  );

  await assert.rejects(
    () => listPods("fake-key"),
    (err) => {
      assert.match(err.message, /HTTP 429/);
      return true;
    }
  );
});

test("listPods: 200 OK ama data alanı eksikse (ör. {}) 'reading myself' TypeError'ı yerine anlaşılır hata fırlatılır", async (t) => {
  t.mock.method(
    https,
    "request",
    mockHttps(() => ({}))
  );

  await assert.rejects(
    () => listPods("fake-key"),
    (err) => {
      assert.match(err.message, /data alanı yok/);
      return true;
    }
  );
});

test("listPods: data.myself null/eksikse (geçersiz API key senaryosu) anlaşılır hata fırlatılır", async (t) => {
  t.mock.method(
    https,
    "request",
    mockHttps(() => ({ data: { myself: null } }))
  );

  await assert.rejects(
    () => listPods("fake-key"),
    (err) => {
      assert.match(err.message, /API Key geçerli mi/);
      return true;
    }
  );
});
