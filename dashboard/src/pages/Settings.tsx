import { useState } from "react";
import { adminToken, API_URL, setAdminToken } from "../api";
import { Card } from "../components/ui";

export default function Settings() {
  const [token, setToken] = useState(adminToken());
  const [saved, setSaved] = useState(false);

  return (
    <div className="page">
      <header className="page-head"><h1>Settings</h1></header>
      <Card title="Admin token">
        <p className="muted">
          Reading the dashboard needs no token. Approving or rejecting an action does. The token is kept only in
          this browser and sent to the API as <code>X-Admin-Token</code>.
        </p>
        <div className="row">
          <input
            type="password"
            value={token}
            placeholder="Paste the ADMIN_TOKEN set on the server"
            onChange={(e) => { setToken(e.target.value); setSaved(false); }}
          />
          <button onClick={() => { setAdminToken(token.trim()); setSaved(true); }}>Save</button>
          <button onClick={() => { setAdminToken(""); setToken(""); setSaved(true); }}>Remove</button>
        </div>
        {saved && <p className="ok-text">Saved.</p>}
      </Card>
      <Card title="API">
        <p>This dashboard reads from <code>{API_URL}</code>.</p>
      </Card>
    </div>
  );
}
