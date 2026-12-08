import { Routes, Route } from "react-router-dom";
import Layout from "./components/Layout";
import ProtectedRoute from "./components/ProtectedRoute";
import Login from "./pages/Login";
import Register from "./pages/Register";
import Dashboard from "./pages/Dashboard";
import Repositories from "./pages/Repositories";
import RepoDetail from "./pages/RepoDetail";
import Chat from "./pages/Chat";
import Agents from "./pages/Agents";
import Approvals from "./pages/Approvals";
import Monitoring from "./pages/Monitoring";

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/register" element={<Register />} />
      <Route
        element={
          <ProtectedRoute>
            <Layout />
          </ProtectedRoute>
        }
      >
        <Route path="/" element={<Dashboard />} />
        <Route path="/repositories" element={<Repositories />} />
        <Route path="/repositories/:id" element={<RepoDetail />} />
        <Route path="/chat" element={<Chat />} />
        <Route path="/agents" element={<Agents />} />
        <Route path="/approvals" element={<Approvals />} />
        <Route path="/monitoring" element={<Monitoring />} />
      </Route>
    </Routes>
  );
}
