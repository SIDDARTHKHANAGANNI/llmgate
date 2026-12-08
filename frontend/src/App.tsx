import { useState } from "react";
import { Navigate, Outlet, Route, Routes } from "react-router-dom";
import { getToken, setToken } from "./api";
import Layout from "./components/Layout";
import Dashboard from "./pages/Dashboard";
import Keys from "./pages/Keys";
import Login from "./pages/Login";
import Playground from "./pages/Playground";

function Protected({ token }: { token: string | null }) {
  if (!token) return <Navigate to="/login" replace />;
  return <Outlet />;
}

export default function App() {
  const [token, setTokenState] = useState<string | null>(getToken());

  const handleLogin = (value: string) => {
    setToken(value);
    setTokenState(value);
  };

  const handleLogout = () => {
    setToken(null);
    setTokenState(null);
  };

  return (
    <Routes>
      <Route
        path="/login"
        element={
          token ? <Navigate to="/" replace /> : <Login onLogin={handleLogin} />
        }
      />
      <Route element={<Protected token={token} />}>
        <Route element={<Layout onLogout={handleLogout} />}>
          <Route path="/" element={<Dashboard />} />
          <Route path="/keys" element={<Keys />} />
          <Route path="/playground" element={<Playground />} />
        </Route>
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
