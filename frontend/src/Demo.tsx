import { useState, useRef, useMemo } from 'react';
import { Canvas, useFrame } from '@react-three/fiber';
import { OrbitControls, Text, Stars, Float, MeshDistortMaterial } from '@react-three/drei';
import * as THREE from 'three';

/**
 * A 3D line between two points.
 *
 * The intrinsic <line> element cannot be used here: React's own JSX types
 * claim `line` for SVGLineElement, so it never resolves to the three.js
 * object and `tsc -b` fails. Building the THREE.Line ourselves and handing
 * it to <primitive> sidesteps the name collision entirely.
 */
function Link3D({
  from,
  to,
  color,
  opacity = 1,
  lineRef,
}: {
  from: [number, number, number];
  to: [number, number, number];
  color: string;
  opacity?: number;
  lineRef?: React.RefObject<THREE.Line | null>;
}) {
  const line = useMemo(() => {
    const geometry = new THREE.BufferGeometry().setFromPoints([
      new THREE.Vector3(...from),
      new THREE.Vector3(...to),
    ]);
    const material = new THREE.LineBasicMaterial({ color, transparent: true, opacity });
    return new THREE.Line(geometry, material);
  }, [from, to, color, opacity]);

  if (lineRef) lineRef.current = line;
  return <primitive object={line} />;
}

// --- Phase 1: Blind Agent (Fails) ---
function ScenePhase0() {
  const lineRef = useRef<THREE.Line>(null);
  
  useFrame(({ clock }) => {
    const t = clock.getElapsedTime();
    if (lineRef.current) {
      // Simulate line breaking by changing opacity or material
      (lineRef.current.material as THREE.LineBasicMaterial).opacity = Math.max(0, 1 - (t % 3));
    }
  });

  return (
    <group>
      {/* Database Node */}
      <Float speed={2} rotationIntensity={0.5} floatIntensity={1}>
        <mesh position={[-2, 0, 0]}>
          <boxGeometry args={[1, 1, 1]} />
          <meshStandardMaterial color="#ff3333" emissive="#550000" />
        </mesh>
        <Text position={[-2, -1, 0]} fontSize={0.3} color="white">fiction-retail.customers</Text>
        <Text position={[-2, 1, 0]} fontSize={0.2} color="#ff3333">❌ Dropped 'email'</Text>
      </Float>

      {/* Breaking Line */}
      <Link3D from={[-2, 0, 0]} to={[2, 0, 0]} color="#ff0000" lineRef={lineRef} />

      {/* ML Model Node (Crashing) */}
      <Float speed={5} rotationIntensity={2} floatIntensity={2}>
        <mesh position={[2, 0, 0]}>
          <icosahedronGeometry args={[0.8, 0]} />
          <MeshDistortMaterial color="#555555" distort={0.5} speed={2} />
        </mesh>
        <Text position={[2, -1, 0]} fontSize={0.3} color="white">customer_ltv_model</Text>
        <Text position={[2, 1, 0]} fontSize={0.2} color="#ff3333">🔥 FATAL CRASH</Text>
      </Float>
    </group>
  );
}

// --- Phase 2: Agent + DataHub (Context) ---
function ScenePhase1() {
  return (
    <group>
      {/* Central DataHub Node */}
      <Float speed={2}>
        <mesh position={[0, 1.5, -2]}>
          <sphereGeometry args={[1, 32, 32]} />
          <meshStandardMaterial color="#0055ff" wireframe />
        </mesh>
        <Text position={[0, 3, -2]} fontSize={0.4} color="#00aaff">DataHub Graph</Text>
      </Float>

      {/* Connections from DataHub to Nodes */}
      <Link3D from={[0, 1.5, -2]} to={[-2, -1, 0]} color="#00aaff" opacity={0.5} />
      <Link3D from={[0, 1.5, -2]} to={[2, -1, 0]} color="#00aaff" opacity={0.5} />

      {/* Database Node */}
      <mesh position={[-2, -1, 0]}>
        <boxGeometry args={[1, 1, 1]} />
        <meshStandardMaterial color="#ffff00" emissive="#555500" />
      </mesh>
      <Text position={[-2, -2, 0]} fontSize={0.3} color="white">customers</Text>
      <Text position={[-2, 0.5, 0]} fontSize={0.2} color="#ffff00">Glossary: PII</Text>

      {/* ML Node */}
      <mesh position={[2, -1, 0]}>
        <icosahedronGeometry args={[0.8, 0]} />
        <meshStandardMaterial color="#00ff00" emissive="#005500" />
      </mesh>
      <Text position={[2, -2, 0]} fontSize={0.3} color="white">customer_ltv_model</Text>
      
      {/* Agent Observer */}
      <Float speed={3}>
        <mesh position={[0, -1, 2]}>
          <octahedronGeometry args={[0.4]} />
          <meshStandardMaterial color="#ffffff" emissive="#888888" />
        </mesh>
        <Text position={[0, 0, 2]} fontSize={0.2} color="white">Passive Agent</Text>
      </Float>
    </group>
  );
}

// --- Phase 3: Agent + DataHub + MLGuard (Solution) ---
function ScenePhase2() {
  const shieldRef = useRef<THREE.Mesh>(null);
  
  useFrame(({ clock }) => {
    if (shieldRef.current) {
      shieldRef.current.rotation.y = clock.getElapsedTime() * 2;
    }
  });

  return (
    <group>
      {/* Database Node */}
      <mesh position={[-3, 0, 0]}>
        <boxGeometry args={[1, 1, 1]} />
        <meshStandardMaterial color="#00ffff" emissive="#005555" />
      </mesh>
      
      {/* Shield (MLGuard) */}
      <mesh ref={shieldRef} position={[-1, 0, 0]}>
        <torusGeometry args={[0.8, 0.1, 16, 100]} />
        <meshStandardMaterial color="#00ffaa" emissive="#00ffaa" wireframe />
      </mesh>
      <Text position={[-1, 1.2, 0]} fontSize={0.3} color="#00ffaa">Model Guardian</Text>
      <Text position={[-1, -1.2, 0]} fontSize={0.2} color="#00ffaa">🛡️ ACTION BLOCKED</Text>
      <Text position={[-1, -1.5, 0]} fontSize={0.15} color="white">Auto-fixing: Deprecate column instead</Text>

      {/* Safe Pathway */}
      <Link3D from={[-3, 0, 0]} to={[3, 0, 0]} color="#00ffaa" />

      {/* ML Node (Safe) */}
      <Float speed={2}>
        <mesh position={[3, 0, 0]}>
          <icosahedronGeometry args={[0.8, 0]} />
          <meshStandardMaterial color="#00ff00" emissive="#005500" />
        </mesh>
        <Text position={[3, -1, 0]} fontSize={0.3} color="white">customer_ltv_model</Text>
        <Text position={[3, 1, 0]} fontSize={0.2} color="#00ff00">✅ 100% HEALTHY</Text>
      </Float>
    </group>
  );
}

export default function Demo() {
  const [phase, setPhase] = useState(0);

  const phaseDetails = [
    {
      title: "1. The Blind Agent",
      desc: "Agent without context drops a column. The ML Pipeline crashes silently."
    },
    {
      title: "2. The Informed Agent",
      desc: "Agent reads DataHub context (Lineage & PII Tags). It knows the risk, but acts passively."
    },
    {
      title: "3. MLGuard: Active Governance",
      desc: "Agent uses DataHub Context to ACTIVELY block the CI/CD pipeline and auto-fix the PR."
    }
  ];

  return (
    <div style={{ width: '100vw', height: '100vh', backgroundColor: '#0a0a0a', color: 'white', display: 'flex', flexDirection: 'column' }}>
      
      {/* Overlay UI */}
      <div style={{ position: 'absolute', top: '10%', left: '50%', transform: 'translateX(-50%)', zIndex: 10, textAlign: 'center' }}>
        <h1 style={{ fontSize: '2.5rem', fontWeight: 'bold', margin: 0, textShadow: '0 2px 10px rgba(0,0,0,0.5)' }}>
          {phaseDetails[phase].title}
        </h1>
        <p style={{ fontSize: '1.2rem', color: '#aaaaaa', maxWidth: '600px', margin: '10px auto' }}>
          {phaseDetails[phase].desc}
        </p>
        
        <div style={{ display: 'flex', gap: '20px', justifyContent: 'center', marginTop: '30px' }}>
          <button 
            className="btn btn-primary" 
            onClick={() => setPhase(Math.max(0, phase - 1))}
            disabled={phase === 0}
          >
            Previous
          </button>
          <button 
            className="btn btn-primary" 
            onClick={() => setPhase(Math.min(2, phase + 1))}
            disabled={phase === 2}
          >
            Next Scenario
          </button>
        </div>
      </div>

      {/* 3D Canvas */}
      <div style={{ flex: 1 }}>
        <Canvas camera={{ position: [0, 0, 8], fov: 50 }}>
          <color attach="background" args={['#050505']} />
          <ambientLight intensity={0.5} />
          <pointLight position={[10, 10, 10]} intensity={1} />
          <Stars radius={100} depth={50} count={5000} factor={4} saturation={0} fade speed={1} />
          <OrbitControls enableZoom={false} autoRotate={phase === 1} autoRotateSpeed={0.5} />
          
          {phase === 0 && <ScenePhase0 />}
          {phase === 1 && <ScenePhase1 />}
          {phase === 2 && <ScenePhase2 />}
        </Canvas>
      </div>
    </div>
  );
}
