/**
 * Minimal API client for DrishtiV2 E2E proof setup, telemetry inspection, and cleanup.
 * Talks directly to the backend API (default http://127.0.0.1:8000/v1).
 */
export class DrishtiApi {
  constructor(apiBase = process.env.DRISHTI_API_URL || "http://127.0.0.1:8000/v1") {
    this.apiBase = apiBase.replace(/\/$/, "");
    this.guardianToken = null;
  }

  async req(method, path, { token, body } = {}) {
    const headers = {};
    if (token) headers.Authorization = `Bearer ${token}`;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const res = await fetch(`${this.apiBase}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    const text = await res.text();
    let json = null;
    try {
      json = text ? JSON.parse(text) : null;
    } catch {
      json = text;
    }
    if (!res.ok) {
      throw new Error(`${method} ${path} -> HTTP ${res.status}: ${typeof json === "string" ? json : JSON.stringify(json)}`);
    }
    return json;
  }

  async loginGuardian(
    email = process.env.DRISHTI_GUARDIAN_EMAIL || "demo@drishti.local",
    password = process.env.DRISHTI_GUARDIAN_PASSWORD || "demo-password",
  ) {
    const data = await this.req("POST", "/auth/login", { body: { email, password } });
    this.guardianToken = data.access_token;
    return this.guardianToken;
  }

  async createLinkCode() {
    return this.req("POST", "/family/link-code", { token: this.guardianToken });
  }

  async listDevices() {
    return this.req("GET", "/family/devices", { token: this.guardianToken });
  }

  async deleteDevice(deviceId) {
    return this.req("DELETE", `/family/devices/${deviceId}`, { token: this.guardianToken });
  }

  async listChildren() {
    return this.req("GET", "/children", { token: this.guardianToken });
  }

  async ensureChild(name = "E2E Proof", grade = "8") {
    const children = await this.listChildren();
    const existing = children.find((c) => c.name === name);
    if (existing) return existing;
    return this.req("POST", "/children", {
      token: this.guardianToken,
      body: { name, grade, avatar: "rocket" },
    });
  }

  async wipeChildData(childId) {
    return this.req("DELETE", `/children/${childId}/data`, { token: this.guardianToken });
  }

  async listHomework(childId) {
    const qs = childId ? `?child_id=${encodeURIComponent(childId)}` : "";
    const data = await this.req("GET", `/homework${qs}`, { token: this.guardianToken });
    return data.homework || [];
  }

  async ensureHomework({ childId, title, subject, grade = "8", questions }) {
    const existing = (await this.listHomework(childId)).find((h) => h.title === title);
    if (existing) {
      return { homework_id: existing.homework_id };
    }
    return this.createHomework({ childId, title, subject, grade, questions });
  }

  async createHomework({ childId, title, subject, grade = "8", questions }) {
    return this.req("POST", "/homework", {
      token: this.guardianToken,
      body: { child_id: childId, title, subject, grade, questions },
    });
  }

  async startHomework(deviceToken, childId, homeworkId, pin = null) {
    return this.req("POST", `/kid/children/${childId}/homework/${homeworkId}/start`, {
      token: deviceToken,
      body: { pin },
    });
  }

  async getAttempt(attemptId, stationToken) {
    return this.req("GET", `/practice-attempts/${attemptId}`, { token: stationToken });
  }
}
