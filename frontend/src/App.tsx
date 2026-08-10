import { BrowserRouter, Routes, Route, Link } from 'react-router-dom';
import Dashboard from './Dashboard';
import Demo from './Demo';
import './index.css';

export default function App() {
  return (
    <BrowserRouter>
      {/* Navigation for demo purposes */}
      <div style={{ position: 'absolute', top: 10, left: 10, zIndex: 9999, display: 'flex', gap: '10px' }}>
        <Link to="/" className="btn btn-primary" style={{ padding: '4px 12px', fontSize: '12px' }}>Dashboard</Link>
        <Link to="/demo" className="btn btn-primary" style={{ padding: '4px 12px', fontSize: '12px' }}>3D Pitch Demo</Link>
      </div>
      
      <Routes>
        <Route path="/" element={<Dashboard />} />
        <Route path="/demo" element={<Demo />} />
      </Routes>
    </BrowserRouter>
  );
}
