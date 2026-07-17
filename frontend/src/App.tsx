import { Routes, Route, Navigate } from 'react-router-dom';
import { useAuth } from './auth/useAuth';
import HackathonList from './pages/HackathonList';
import Analytics from './pages/Analytics';
import PipelineStatus from './pages/PipelineStatus';

function App() {
  const { isAuthenticated, isLoading, login } = useAuth();

  if (isLoading) {
    return <div>Loading...</div>;
  }

  if (!isAuthenticated) {
    return (
      <div style={{ textAlign: 'center', marginTop: '4rem' }}>
        <h1>HackOps AI Dashboard</h1>
        <p>Please log in to continue.</p>
        <button onClick={login}>Log in with Cognito</button>
      </div>
    );
  }

  return (
    <div>
      <nav style={{ padding: '1rem', borderBottom: '1px solid #ccc' }}>
        <a href="/" style={{ marginRight: '1rem' }}>Hackathons</a>
        <a href="/analytics" style={{ marginRight: '1rem' }}>Analytics</a>
        <a href="/pipeline" style={{ marginRight: '1rem' }}>Pipeline Status</a>
      </nav>
      <main style={{ padding: '1rem' }}>
        <Routes>
          <Route path="/" element={<HackathonList />} />
          <Route path="/analytics" element={<Analytics />} />
          <Route path="/pipeline" element={<PipelineStatus />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}

export default App;
