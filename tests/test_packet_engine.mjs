import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const root = '/data/user/0/com.vscodroid/files/projects';
const engineSrc = fs.readFileSync(
  path.join(root, 'netacad-ciscou-pro/app/src/main/assets/packet_engine.js'),
  'utf8'
);
const sandbox = { window: {}, globalThis: {} };
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.runInNewContext(engineSrc, sandbox, { filename: 'packet_engine.js' });
const E = sandbox.GeminiPacketEngine;

// 1. Directional Antenna Angle Gain Roll-off
const ap = { azimuth: 90, beamwidth: 60, gainDbi: 10 };
const onAxis = E.directionalAntennaGainDb(ap, 90);
const halfEdge = E.directionalAntennaGainDb(ap, 120);
const rearLobe = E.directionalAntennaGainDb(ap, 270);
assert.equal(onAxis, 10);
assert.ok(Math.abs(halfEdge - 7.0) < 0.05, `Expected -3dB at half-beamwidth, got ${halfEdge}`);
assert.ok(rearLobe <= -7.5, `Expected strong back-lobe attenuation, got ${rearLobe}`);

// 2. Line-of-Sight Wall Raycasting & Fresnel Clearance
const rfLab = E.getPresetLab('rf_sight');
const sectorAp = rfLab.devices.find((d) => d.id === 'ap1');
const clearPoint = E.evaluateRfSight(sectorAp, 310, 220, 1.2, rfLab.walls, rfLab.scaleMetersPerPx);
const behindConcrete = E.evaluateRfSight(sectorAp, 480, 420, 1.2, rfLab.walls, rfLab.scaleMetersPerPx);
assert.equal(clearPoint.losClear, true);
assert.equal(clearPoint.wallLossDb, 0);
assert.equal(behindConcrete.losClear, false);
assert.ok(behindConcrete.wallLossDb >= 12.0, `Expected concrete wall loss >= 12 dB, got ${behindConcrete.wallLossDb}`);
assert.ok(clearPoint.rssiDbm > behindConcrete.rssiDbm + 15);
assert.ok(behindConcrete.maxF1RadiusM > 0);

// 3. STP Loop Blocking & Multi-Hop OSPF Packet Sight
const vlanLab = E.getPresetLab('vlan_stp');
const blocked = E.computeStpStates(vlanLab);
assert.equal(blocked.size, 1, 'Expected 1 redundant trunk link blocked by STP');
const vlanPing = E.simulatePacketPath(vlanLab, 'pc1', 'pc2', 'ICMP');
assert.equal(vlanPing.ok, true, vlanPing.reason);

const ospfLab = E.getPresetLab('ospf');
const ospfPing = E.simulatePacketPath(ospfLab, 'pc1', 'srv1', 'ICMP');
assert.equal(ospfPing.ok, true, ospfPing.reason);
assert.ok(ospfPing.hops.length >= 4, 'Expected multi-hop path through switch and both OSPF routers');

// 4. Cisco IOS CLI State Mutation & Ping
const iosRes1 = E.runIosCommand(ospfLab, 'r1', 'show ip int br');
assert.ok(iosRes1.output.includes('192.168.1.1'));
E.runIosCommand(ospfLab, 'r1', 'enable');
E.runIosCommand(ospfLab, 'r1', 'configure terminal');
E.runIosCommand(ospfLab, 'r1', 'hostname Edge-Core');
assert.equal(ospfLab.devices.find((d) => d.id === 'r1').name, 'Edge-Core');
const pingOut = E.runIosCommand(ospfLab, 'pc1', 'ping 172.16.10.50');
assert.ok(pingOut.output.includes('100 percent'));

// 5. Syntax-check both browser bridge scripts in VM
for (const rel of [
  'cloud-skills-studio/app/src/main/assets/skills_bridge.js',
  'netacad-ciscou-pro/app/src/main/assets/netacad_bridge.js',
]) {
  const code = fs.readFileSync(path.join(root, rel), 'utf8');
  new vm.Script(code, { filename: rel });
}

console.log('ALL_PACKET_ENGINE_AND_BRIDGE_TESTS_PASSED');
