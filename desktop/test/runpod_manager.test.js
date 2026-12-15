const test = require("node:test");
const assert = require("node:assert/strict");
const https = require("https");
const { EventEmitter } = require("events");
const { ensurePodRunning } = require("../src/main/runpod_manager");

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
