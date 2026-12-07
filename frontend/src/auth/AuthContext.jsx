import { createContext, useContext, useEffect, useState } from "react";
import api from "../api/client";

const AuthContext = createContext(undefined);

export function AuthProvider({ children }) {
  const [token, setToken] = useState(() =>
    localStorage.getItem("devpilot_token")
  );
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);

  // On load (or when the token changes) fetch the current user to validate it.
  useEffect(() => {
    if (!token) {
      setLoading(false);
      return;
    }
    api
      .get("/api/users/me")
      .then((r) => setUser(r.data))
      .catch(() => {
        localStorage.removeItem("devpilot_token");
        setToken(null);
      })
      .finally(() => setLoading(false));
  }, [token]);

  const login = async (email, password) => {
    const r = await api.post("/api/auth/login", { email, password });
    localStorage.setItem("devpilot_token", r.data.access_token);
    setUser(r.data.user);
    setToken(r.data.access_token);
  };

  const register = async (name, email, password) => {
    await api.post("/api/auth/register", { name, email, password });
    await login(email, password);
  };

  const logout = () => {
    localStorage.removeItem("devpilot_token");
    setToken(null);
    setUser(null);
  };

  return (
    <AuthContext.Provider
      value={{ user, token, loading, login, register, logout }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within an AuthProvider");
  return ctx;
}
