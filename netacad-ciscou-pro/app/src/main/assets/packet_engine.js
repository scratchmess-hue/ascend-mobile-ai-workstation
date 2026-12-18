/**
 * Gemini Packet Studio — Pure Deterministic Network, RF Angles, Lines & Line-of-Sight Engine.
 * Works both inside Android WebView (window.GeminiPacketEngine) and Node.js (module.exports) for automated tests.
 */
(function (root) {
  'use strict';

  const WALL_MATERIALS = {
    drywall: { label: 'Drywall', lossDb: 3.0, color: '#94A3B8', heightM: 3.0 },
    glass: { label: 'Tinted Glass', lossDb: 4.5, color: '#38BDF8', heightM: 3.0 },
    brick: { label: 'Brick Wall', lossDb: 8.5, color: '#F97316', heightM: 3.5 },
    concrete: { label: 'Concrete', lossDb: 12.5, color: '#64748B', heightM: 4.0 },
    metal: { label: 'Metal / Elevator', lossDb: 18.5, color: '#EC4899', heightM: 4.5 },
  };

  function ipToInt(ip) {
    if (!ip || typeof ip !== 'string') return null;
    const parts = ip.trim().split('.');
    if (parts.length !== 4) return null;
    let out = 0;
    for (let i = 0; i < 4; i++) {
      const n = Number(parts[i]);
      if (!Number.isInteger(n) || n < 0 || n > 255) return null;
      out = (out << 8) | n;
    }
    return out >>> 0;
  }

  function intToIp(n) {
    return [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255].join('.');
  }

  function sameSubnet(ipA, maskA, ipB) {
    const a = ipToInt(ipA);
    const m = ipToInt(maskA);
    const b = ipToInt(ipB);
    if (a === null || m === null || b === null) return false;
    return (a & m) === (b & m);
  }

  function subnetNetwork(ip, mask) {
    const a = ipToInt(ip);
    const m = ipToInt(mask);
    if (a === null || m === null) return null;
    return (a & m) >>> 0;
  }

  function maskPrefixLen(mask) {
    let m = ipToInt(mask);
    if (m === null) return 0;
    let count = 0;
    for (let i = 31; i >= 0; i--) {
      if ((m >>> i) & 1) count++;
    }
    return count;
  }

  function wrapAngleDeg(deg) {
    let d = ((deg % 360) + 360) % 360;
    if (d > 180) d -= 360;
    return d;
  }

  /**
   * 2D Segment-Segment intersection for Line-of-Sight raycasting.
   * Returns { hit: boolean, t: number, u: number, x: number, y: number }
   */
  function segmentIntersection(x1, y1, x2, y2, x3, y3, x4, y4) {
    const denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4);
    if (Math.abs(denom) < 1e-9) return { hit: false };
    const t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom;
    const u = -((x1 - x2) * (y1 - y3) - (y1 - y2) * (x1 - x3)) / denom;
    if (t >= 0 && t <= 1 && u >= 0 && u <= 1) {
      return {
        hit: true,
        t,
        u,
        x: x1 + t * (x2 - x1),
        y: y1 + t * (y2 - y1),
      };
    }
    return { hit: false };
  }

  /**
   * Directional Antenna Gain at target angle (degrees, 0 = East, 90 = South/Down on canvas).
   */
  function directionalAntennaGainDb(ap, angleDeg) {
    const beamwidth = Math.max(15, Math.min(360, Number(ap.beamwidth || 360)));
    const maxGain = Number(ap.gainDbi != null ? ap.gainDbi : 4);
    if (beamwidth >= 359) return maxGain;

    const az = Number(ap.azimuth || 0);
    const delta = Math.abs(wrapAngleDeg(angleDeg - az));
    const halfBw = beamwidth / 2;
    if (delta <= halfBw) {
      // Raised cosine -3dB at beamwidth edge
      const norm = delta / halfBw;
      return maxGain - 3.0 * (norm * norm);
    }
    // Side/back-lobe rolloff down to -18 dB front-to-back ratio
    const backNorm = Math.min(1, (delta - halfBw) / Math.max(1, 180 - halfBw));
    return maxGain - 3.0 - 15.0 * backNorm;
  }

  /**
   * Evaluate exact RF Line-of-Sight, Angle Gain, FSPL, Wall Attenuation, and 1st Fresnel Zone
   * between an AP/Antenna and a target point (rx, ry, rxHeightM).
   */
  function evaluateRfSight(ap, rx, ry, rxHeightM, walls, metersPerPx) {
    const scale = metersPerPx || 0.15;
    const dxPx = rx - ap.x;
    const dyPx = ry - ap.y;
    const dist2dM = Math.max(0.5, Math.hypot(dxPx, dyPx) * scale);
    const txH = Number(ap.heightM != null ? ap.heightM : 3.0);
    const rxH = Number(rxHeightM != null ? rxHeightM : 1.2);
    const dzM = rxH - txH;
    const dist3dM = Math.hypot(dist2dM, dzM);

    const freqGhz = Number(ap.freqGhz || 5.0);
    const freqMhz = freqGhz * 1000;
    // Free Space Path Loss (dB)
    const fsplDb = 20 * Math.log10(dist3dM) + 20 * Math.log10(freqMhz) - 27.55;

    // Horizontal azimuth angle & elevation angle
    const rayAzDeg = (Math.atan2(dyPx, dxPx) * 180) / Math.PI;
    const horizGainDb = directionalAntennaGainDb(ap, rayAzDeg);
    const elevRayDeg = (Math.atan2(dzM, dist2dM) * 180) / Math.PI;
    const elevTiltDeg = Number(ap.elevationDeg || 0);
    const elevPenaltyDb = Math.min(12, Math.abs(elevRayDeg - elevTiltDeg) * 0.18);

    // Raycast against all walls/obstacles
    const hits = [];
    let wallLossDb = 0;
    let blockedFresnel = false;
    for (const w of walls || []) {
      const hit = segmentIntersection(ap.x, ap.y, rx, ry, w.x1, w.y1, w.x2, w.y2);
      if (hit.hit) {
        const mat = WALL_MATERIALS[w.material] || WALL_MATERIALS.concrete;
        const wallH = Number(w.heightM != null ? w.heightM : mat.heightM);
        const losHeightAtHit = txH + hit.t * (rxH - txH);
        // 1st Fresnel zone radius at fraction t along path
        const d1Km = (dist3dM * hit.t) / 1000;
        const d2Km = (dist3dM * (1 - hit.t)) / 1000;
        const totalKm = Math.max(0.001, dist3dM / 1000);
        const f1RadiusM = 17.32 * Math.sqrt((d1Km * d2Km) / (freqGhz * totalKm));
        const clearanceM = losHeightAtHit - wallH;
        const penetratesWall = losHeightAtHit <= wallH + 0.6 * f1RadiusM;

        if (penetratesWall) {
          wallLossDb += Number(w.lossDb != null ? w.lossDb : mat.lossDb);
          if (losHeightAtHit < wallH) blockedFresnel = true;
        }
        hits.push({
          wallId: w.id,
          material: w.material,
          label: mat.label,
          x: hit.x,
          y: hit.y,
          t: hit.t,
          lossDb: penetratesWall ? Number(w.lossDb != null ? w.lossDb : mat.lossDb) : 0,
          fresnelRadiusM: Number(f1RadiusM.toFixed(2)),
          clearanceM: Number(clearanceM.toFixed(2)),
          blocked: penetratesWall,
        });
      }
    }

    hits.sort((a, b) => a.t - b.t);
    const txPowerDbm = Number(ap.txPowerDbm != null ? ap.txPowerDbm : 20);
    const rssiDbm = txPowerDbm + horizGainDb - elevPenaltyDb - fsplDb - wallLossDb;
    const noiseFloorDbm = -95;
    const snrDb = rssiDbm - noiseFloorDbm;

    let quality = 'Excellent';
    if (rssiDbm < -85) quality = 'Dead Zone';
    else if (rssiDbm < -75) quality = 'Weak';
    else if (rssiDbm < -65) quality = 'Fair';
    else if (rssiDbm < -55) quality = 'Good';

    const maxF1RadiusM = Number((8.656 * Math.sqrt((dist3dM / 1000) / freqGhz)).toFixed(2));

    return {
      dist2dM: Number(dist2dM.toFixed(2)),
      dist3dM: Number(dist3dM.toFixed(2)),
      rayAzDeg: Number(((rayAzDeg + 360) % 360).toFixed(1)),
      elevRayDeg: Number(elevRayDeg.toFixed(1)),
      horizGainDb: Number(horizGainDb.toFixed(1)),
      fsplDb: Number(fsplDb.toFixed(1)),
      wallLossDb: Number(wallLossDb.toFixed(1)),
      rssiDbm: Number(rssiDbm.toFixed(1)),
      snrDb: Number(snrDb.toFixed(1)),
      quality,
      losClear: hits.every((h) => !h.blocked),
      blockedFresnel,
      maxF1RadiusM,
      hits,
    };
  }

  function createEmptyTopology(name) {
    return {
      name: name || 'Custom Network Lab',
      scaleMetersPerPx: 0.15,
      lineMode: 'orthogonal',
      isometric: false,
      showHeatmap: true,
      showSightlines: true,
      devices: [],
      links: [],
      walls: [],
    };
  }

  function createDevice(opts) {
    const id = opts.id || 'dev_' + Math.random().toString(36).slice(2, 8);
    const type = opts.type || 'pc';
    const baseIfaces = [];
    if (type === 'router' || type === 'firewall') {
      baseIfaces.push(
        { name: 'g0/0', ip: '', mask: '', up: true, mode: 'routed', vlan: 1, mac: genMac(id, 0) },
        { name: 'g0/1', ip: '', mask: '', up: true, mode: 'routed', vlan: 1, mac: genMac(id, 1) },
        { name: 'g0/2', ip: '', mask: '', up: true, mode: 'routed', vlan: 1, mac: genMac(id, 2) }
      );
    } else if (type === 'switch') {
      for (let p = 1; p <= 8; p++) {
        baseIfaces.push({
          name: 'fa0/' + p,
          ip: '',
          mask: '',
          up: true,
          mode: 'access',
          vlan: 1,
          allowedVlans: [1, 10, 20, 30],
          mac: genMac(id, p),
        });
      }
      baseIfaces.push({ name: 'vlan1', ip: '', mask: '', up: true, mode: 'svi', vlan: 1, mac: genMac(id, 99) });
    } else if (type === 'ap') {
      baseIfaces.push(
        { name: 'g0/0', ip: '', mask: '', up: true, mode: 'routed', vlan: 1, mac: genMac(id, 0) },
        { name: 'wlan0', ip: '', mask: '', up: true, mode: 'wireless', vlan: 1, mac: genMac(id, 1) }
      );
    } else {
      baseIfaces.push({ name: 'eth0', ip: '', mask: '', up: true, mode: 'access', vlan: 1, mac: genMac(id, 0) });
    }

    return {
      id,
      name: opts.name || type.toUpperCase(),
      type,
      x: Number(opts.x || 200),
      y: Number(opts.y || 200),
      heightM: opts.heightM != null ? Number(opts.heightM) : type === 'ap' ? 3.2 : 1.1,
      gateway: opts.gateway || '',
      dns: opts.dns || '',
      ssid: opts.ssid || (type === 'ap' ? 'NetAcad-WiFi' : ''),
      wirelessEnabled: Boolean(opts.wirelessEnabled || type === 'ap'),
      azimuth: Number(opts.azimuth || 0),
      elevationDeg: Number(opts.elevationDeg || -5),
      beamwidth: Number(opts.beamwidth || (type === 'ap' ? 120 : 360)),
      txPowerDbm: Number(opts.txPowerDbm != null ? opts.txPowerDbm : 20),
      gainDbi: Number(opts.gainDbi != null ? opts.gainDbi : 6),
      freqGhz: Number(opts.freqGhz || 5.0),
      interfaces: opts.interfaces || baseIfaces,
      staticRoutes: opts.staticRoutes || [],
      ospfNetworks: opts.ospfNetworks || [],
      acls: opts.acls || [],
      vlans: opts.vlans || { 1: 'default' },
      macTable: {},
    };
  }

  function genMac(seed, idx) {
    let h = 0x1234;
    for (let i = 0; i < seed.length; i++) h = (h * 33 + seed.charCodeAt(i)) & 0xffff;
    const b1 = ((h >> 8) & 0xfe) | 0x02;
    const b2 = h & 0xff;
    const b3 = (idx * 17) & 0xff;
    return [b1, b2, 0xaa, 0xbb, 0xcc, b3].map((x) => x.toString(16).padStart(2, '0')).join(':');
  }

  function findIface(dev, name) {
    if (!dev || !dev.interfaces) return null;
    const q = String(name || '').toLowerCase();
    return dev.interfaces.find((i) => i.name.toLowerCase() === q) || null;
  }

  /**
   * Compute Spanning Tree (STP) link blocking states for L2 loops.
   */
  function computeStpStates(topo) {
    const switches = (topo.devices || []).filter((d) => d.type === 'switch');
    const blockedLinkIds = new Set();
    if (switches.length <= 1) return blockedLinkIds;

    // Lowest MAC/ID switch is Root Bridge
    const rootSw = [...switches].sort((a, b) => a.id.localeCompare(b.id))[0];
    const visited = new Set([rootSw.id]);
    const queue = [rootSw.id];
    const treeLinks = new Set();

    while (queue.length > 0) {
      const cur = queue.shift();
      for (const l of topo.links || []) {
        if (l.kind === 'wireless' || l.down) continue;
        let peer = null;
        if (l.a === cur) peer = l.b;
        else if (l.b === cur) peer = l.a;
        if (!peer) continue;
        const peerDev = (topo.devices || []).find((d) => d.id === peer);
        if (!peerDev || peerDev.type !== 'switch') continue;
        if (!visited.has(peer)) {
          visited.add(peer);
          treeLinks.add(l.id);
          queue.push(peer);
        } else if (!treeLinks.has(l.id)) {
          blockedLinkIds.add(l.id);
        }
      }
    }
    return blockedLinkIds;
  }

  /**
   * Simulate full L1/L2/L3/RF packet forwarding from srcDevId to targetIpOrId.
   * Returns { ok, reason, hops: [...], returnOk, returnReason }
   */
  function simulatePacketPath(topo, srcId, targetIpOrId, protocol) {
    const devices = topo.devices || [];
    const byId = new Map(devices.map((d) => [d.id, d]));
    const src = byId.get(srcId);
    if (!src) return { ok: false, reason: 'Source device not found', hops: [] };

    let dstDev = byId.get(targetIpOrId) || null;
    let dstIp = dstDev
      ? (dstDev.interfaces.find((i) => i.ip) || {}).ip || ''
      : String(targetIpOrId || '').trim();

    if (!dstDev && dstIp) {
      for (const d of devices) {
        if ((d.interfaces || []).some((i) => i.ip === dstIp)) {
          dstDev = d;
          break;
        }
      }
    }
    if (!dstIp) {
      return { ok: false, reason: 'Destination has no IPv4 address configured', hops: [] };
    }

    const srcIf = (src.interfaces || []).find((i) => i.ip && i.up);
    if (!srcIf) {
      return { ok: false, reason: `${src.name} has no active interface with an IP address`, hops: [] };
    }

    const stpBlocked = computeStpStates(topo);
    const hops = [];
    const visitedDevs = new Set();
    let cur = src;
    let curIf = srcIf;
    let ttl = 64;
    let reached = false;
    let failReason = '';

    for (let step = 0; step < 20; step++) {
      if (visitedDevs.has(cur.id)) {
        failReason = `Routing loop detected at ${cur.name}`;
        break;
      }
      visitedDevs.add(cur.id);

      // Check if cur owns dstIp
      const ownIf = (cur.interfaces || []).find((i) => i.ip === dstIp && i.up);
      if (ownIf && cur.id !== src.id) {
        hops.push({
          deviceId: cur.id,
          deviceName: cur.name,
          osi: {
            l1: 'Rx OK',
            l2: `Dst MAC ${ownIf.mac}`,
            l3: `${srcIf.ip} -> ${dstIp} (TTL ${ttl})`,
            l4: protocol || 'ICMP Echo Request',
            l7: 'Delivered to local stack',
          },
        });
        reached = true;
        break;
      }

      // Check ACLs on router/firewall
      if ((cur.acls || []).some((a) => a.action === 'deny' && (a.src === 'any' || a.src === srcIf.ip))) {
        failReason = `ACL on ${cur.name} dropped packet from ${srcIf.ip}`;
        break;
      }

      // Pick outgoing interface / next-hop
      let nextHopIp = dstIp;
      let outIf = null;

      if (cur.type === 'pc' || cur.type === 'server') {
        if (sameSubnet(curIf.ip, curIf.mask, dstIp)) {
          outIf = curIf;
          nextHopIp = dstIp;
        } else if (cur.gateway) {
          outIf = curIf;
          nextHopIp = cur.gateway;
        } else {
          failReason = `${cur.name} cannot reach ${dstIp}: no default gateway configured`;
          break;
        }
      } else if (cur.type === 'router' || cur.type === 'firewall') {
        // 1. Directly connected
        outIf = (cur.interfaces || []).find((i) => i.up && i.ip && sameSubnet(i.ip, i.mask, dstIp));
        if (outIf) {
          nextHopIp = dstIp;
        } else {
          // 2. Static routes (longest prefix)
          let bestRoute = null;
          let bestPrefix = -1;
          for (const r of cur.staticRoutes || []) {
            if (sameSubnet(r.network, r.mask, dstIp)) {
              const p = maskPrefixLen(r.mask);
              if (p > bestPrefix) {
                bestPrefix = p;
                bestRoute = r;
              }
            }
          }
          if (bestRoute) {
            nextHopIp = bestRoute.nextHop;
            outIf = (cur.interfaces || []).find(
              (i) => i.up && i.ip && sameSubnet(i.ip, i.mask, nextHopIp)
            );
          } else {
            // 3. OSPF reachability across OSPF-enabled routers
            const ospfOut = findOspfNextHop(topo, cur, dstIp);
            if (ospfOut) {
              outIf = ospfOut.outIf;
              nextHopIp = ospfOut.nextHopIp;
            }
          }
        }
        if (!outIf) {
          failReason = `${cur.name} has no route to ${dstIp}`;
          break;
        }
      }

      // Traverse L2 (physical links + switches + wireless) to reach nextHopIp
      const l2Result = traverseL2ToIp(topo, byId, stpBlocked, cur, outIf, nextHopIp, srcIf.ip, dstIp, ttl, protocol);
      if (!l2Result.ok) {
        hops.push(...l2Result.hops);
        failReason = l2Result.reason;
        break;
      }
      hops.push(...l2Result.hops);
      ttl = Math.max(1, ttl - 1);
      cur = l2Result.nextDevice;
      curIf = l2Result.nextIface;
    }

    if (!reached && !failReason) {
      failReason = 'TTL expired or path exceeded max hops';
    }

    return {
      ok: reached,
      reason: reached ? 'Packet delivered successfully (Echo Reply OK)' : failReason,
      srcIp: srcIf.ip,
      dstIp,
      hops,
    };
  }

  function findOspfNextHop(topo, srcRouter, dstIp) {
    if (!srcRouter.ospfNetworks || srcRouter.ospfNetworks.length === 0) return null;
    const devices = topo.devices || [];
    const byId = new Map(devices.map((d) => [d.id, d]));
    const queue = [{ dev: srcRouter, firstOutIf: null, firstNhIp: null }];
    const seen = new Set([srcRouter.id]);

    while (queue.length > 0) {
      const { dev, firstOutIf, firstNhIp } = queue.shift();
      if (dev.id !== srcRouter.id && (dev.interfaces || []).some((i) => i.up && i.ip && sameSubnet(i.ip, i.mask, dstIp))) {
        return { outIf: firstOutIf, nextHopIp: firstNhIp };
      }
      for (const l of topo.links || []) {
        if (l.down) continue;
        const peerId = l.a === dev.id ? l.b : l.b === dev.id ? l.a : null;
        if (!peerId || seen.has(peerId)) continue;
        const peer = byId.get(peerId);
        if (!peer || peer.type !== 'router' || !peer.ospfNetworks || peer.ospfNetworks.length === 0) continue;
        const aIf = findIface(dev, l.aIf);
        const bIf = findIface(peer, l.bIf);
        if (!aIf || !bIf || !aIf.up || !bIf.up) continue;
        seen.add(peerId);
        queue.push({
          dev: peer,
          firstOutIf: firstOutIf || (l.a === dev.id ? aIf : bIf),
          firstNhIp: firstNhIp || (l.a === dev.id ? bIf.ip : aIf.ip),
        });
      }
    }
    return null;
  }

  function traverseL2ToIp(topo, byId, stpBlocked, startDev, startIf, targetIp, srcIp, dstIp, ttl, protocol) {
    const hops = [];
    const visitedPorts = new Set();
    const queue = [{ dev: startDev, inIface: startIf, vlan: startIf.vlan || 1, trail: [] }];

    while (queue.length > 0) {
      const node = queue.shift();
      const dev = node.dev;

      // Did we arrive at a non-start device that owns targetIp?
      if (dev.id !== startDev.id) {
        const matchIf = (dev.interfaces || []).find((i) => i.up && i.ip === targetIp);
        if (matchIf) {
          return {
            ok: true,
            hops: node.trail,
            nextDevice: dev,
            nextIface: matchIf,
          };
        }
      }

      // Check wireless association if dev is AP or wireless client
      if (dev.wirelessEnabled && dev.type === 'pc') {
        const aps = (topo.devices || []).filter((d) => d.type === 'ap' && d.wirelessEnabled);
        let bestAp = null;
        let bestRf = null;
        for (const ap of aps) {
          const rf = evaluateRfSight(ap, dev.x, dev.y, dev.heightM, topo.walls, topo.scaleMetersPerPx);
          if (!bestRf || rf.rssiDbm > bestRf.rssiDbm) {
            bestRf = rf;
            bestAp = ap;
          }
        }
        if (bestAp && bestRf) {
          if (bestRf.rssiDbm < -85) {
            return {
              ok: false,
              hops: node.trail,
              reason: `RF Signal too weak (${bestRf.rssiDbm} dBm, ${bestRf.wallLossDb} dB wall loss) between ${dev.name} and ${bestAp.name}`,
            };
          }
          const apWlan = findIface(bestAp, 'wlan0');
          const key = `wifi:${dev.id}->${bestAp.id}`;
          if (!visitedPorts.has(key)) {
            visitedPorts.add(key);
            queue.push({
              dev: bestAp,
              inIface: apWlan,
              vlan: node.vlan,
              trail: [
                ...node.trail,
                {
                  fromId: dev.id,
                  toId: bestAp.id,
                  deviceId: bestAp.id,
                  deviceName: bestAp.name,
                  wireless: true,
                  rf: bestRf,
                  osi: {
                    l1: `802.11ax ${bestAp.freqGhz}GHz • RSSI ${bestRf.rssiDbm} dBm • ${bestRf.losClear ? 'Clear LoS' : 'Wall Loss ' + bestRf.wallLossDb + 'dB'}`,
                    l2: `BSSID ${apWlan ? apWlan.mac : ''} • SNR ${bestRf.snrDb} dB`,
                    l3: `${srcIp} -> ${dstIp} (TTL ${ttl})`,
                    l4: protocol || 'ICMP',
                    l7: 'Wireless Association OK',
                  },
                },
              ],
            });
          }
        }
      }

      // Explore wired links
      for (const l of topo.links || []) {
        if (l.down) continue;
        if (stpBlocked.has(l.id)) continue;

        let localIfName = null;
        let remoteId = null;
        let remoteIfName = null;
        if (l.a === dev.id) {
          localIfName = l.aIf;
          remoteId = l.b;
          remoteIfName = l.bIf;
        } else if (l.b === dev.id) {
          localIfName = l.bIf;
          remoteId = l.a;
          remoteIfName = l.aIf;
        } else {
          continue;
        }

        const localIf = findIface(dev, localIfName);
        const remoteDev = byId.get(remoteId);
        const remoteIf = findIface(remoteDev, remoteIfName);
        if (!localIf || !remoteDev || !remoteIf || !localIf.up || !remoteIf.up) continue;

        // If leaving a switch, enforce VLAN membership
        if (dev.type === 'switch') {
          if (localIf.mode === 'access' && localIf.vlan !== node.vlan) continue;
          if (localIf.mode === 'trunk' && localIf.allowedVlans && !localIf.allowedVlans.includes(node.vlan)) continue;
        }
        // Check receiving switch port VLAN
        let nextVlan = node.vlan;
        if (remoteDev.type === 'switch') {
          if (remoteIf.mode === 'access') {
            nextVlan = remoteIf.vlan;
          } else if (remoteIf.mode === 'trunk') {
            if (remoteIf.allowedVlans && !remoteIf.allowedVlans.includes(node.vlan)) continue;
          }
        }

        const portKey = `${dev.id}:${localIf.name}->${remoteDev.id}:${remoteIf.name}`;
        if (visitedPorts.has(portKey)) continue;
        visitedPorts.add(portKey);

        const lenM = (Math.hypot(remoteDev.x - dev.x, remoteDev.y - dev.y) * (topo.scaleMetersPerPx || 0.15)).toFixed(1);
        const hopEntry = {
          linkId: l.id,
          fromId: dev.id,
          toId: remoteDev.id,
          deviceId: remoteDev.id,
          deviceName: remoteDev.name,
          osi: {
            l1: `${l.medium || 'Cat6'} ${lenM}m • 1000BASE-T Full`,
            l2: `${localIf.mac} -> ${remoteIf.mac} (VLAN ${nextVlan})`,
            l3: `${srcIp} -> ${dstIp} (TTL ${ttl})`,
            l4: protocol || 'ICMP',
            l7: `Forwarded via ${localIf.name} -> ${remoteIf.name}`,
          },
        };

        queue.push({
          dev: remoteDev,
          inIface: remoteIf,
          vlan: nextVlan,
          trail: [...node.trail, hopEntry],
        });
      }
    }

    return {
      ok: false,
      hops,
      reason: `No L2/RF path from ${startDev.name} to ${targetIp} (check link up/down, VLANs, STP, or RF LoS)`,
    };
  }

  /**
   * Minimal authentic Cisco IOS CLI interpreter for any device.
   */
  function runIosCommand(topo, deviceId, rawCmd) {
    const dev = (topo.devices || []).find((d) => d.id === deviceId);
    if (!dev) return { output: '% Device not found', mode: 'exec' };
    if (!dev._cli) dev._cli = { priv: false, config: false, iface: null };

    const cmd = String(rawCmd || '').trim();
    if (!cmd) return { output: '', mode: dev._cli.config ? 'config' : dev._cli.priv ? 'priv' : 'exec' };
    const low = cmd.toLowerCase();
    const tokens = cmd.split(/\s+/);

    if (low === '?' || low === 'help') {
      return {
        output: [
          'Available IOS Commands:',
          '  enable | disable',
          '  configure terminal | exit | end',
          '  hostname <name>',
          '  interface <g0/0 | fa0/1 | ...>',
          '  ip address <ip> <mask> | no shutdown | shutdown',
          '  switchport mode access|trunk | switchport access vlan <id>',
          '  ip route <network> <mask> <next-hop>',
          '  router ospf <pid> | network <net> <wildcard> area <id>',
          '  show ip interface brief | show ip route | show vlan brief',
          '  show spanning-tree | show wireless | show running-config',
          '  ping <ip> | traceroute <ip>',
        ].join('\n'),
        mode: dev._cli.config ? 'config' : dev._cli.priv ? 'priv' : 'exec',
      };
    }

    if (low === 'en' || low === 'enable') {
      dev._cli.priv = true;
      return { output: '', mode: 'priv' };
    }
    if (low === 'disable') {
      dev._cli.priv = false;
      dev._cli.config = false;
      dev._cli.iface = null;
      return { output: '', mode: 'exec' };
    }
    if (low === 'end') {
      dev._cli.config = false;
      dev._cli.iface = null;
      return { output: '', mode: dev._cli.priv ? 'priv' : 'exec' };
    }
    if (low === 'exit') {
      if (dev._cli.iface) dev._cli.iface = null;
      else if (dev._cli.config) dev._cli.config = false;
      return { output: '', mode: dev._cli.config ? 'config' : dev._cli.priv ? 'priv' : 'exec' };
    }
    if (low.startsWith('conf')) {
      if (!dev._cli.priv) return { output: '% Enter privileged EXEC with "enable" first', mode: 'exec' };
      dev._cli.config = true;
      dev._cli.iface = null;
      return { output: 'Enter configuration commands, one per line. End with CNTL/Z.', mode: 'config' };
    }

    if (dev._cli.config) {
      if (low.startsWith('hostname ') && tokens[1]) {
        dev.name = tokens[1];
        return { output: '', mode: 'config' };
      }
      if (low.startsWith('int') && tokens[1]) {
        const iface = findIface(dev, tokens[1]);
        if (!iface) return { output: `% Invalid interface ${tokens[1]}`, mode: 'config' };
        dev._cli.iface = iface.name;
        return { output: '', mode: 'config-if' };
      }
      if (low.startsWith('ip route ') && tokens.length >= 4) {
        dev.staticRoutes.push({ network: tokens[2], mask: tokens[3], nextHop: tokens[4] || '' });
        return { output: '', mode: 'config' };
      }
      if (low.startsWith('router ospf ')) {
        if (!dev.ospfNetworks) dev.ospfNetworks = [];
        return { output: '', mode: 'config-router' };
      }
      if (low.startsWith('network ') && tokens.length >= 5) {
        dev.ospfNetworks.push({ network: tokens[1], wildcard: tokens[2], area: tokens[4] });
        return { output: '', mode: 'config-router' };
      }
      if (dev._cli.iface) {
        const iface = findIface(dev, dev._cli.iface);
        if (low.startsWith('ip address ') && tokens.length >= 4) {
          iface.ip = tokens[2];
          iface.mask = tokens[3];
          return { output: '', mode: 'config-if' };
        }
        if (low === 'no shut' || low === 'no shutdown') {
          iface.up = true;
          return { output: `%LINK-3-UPDOWN: Interface ${iface.name}, changed state to up`, mode: 'config-if' };
        }
        if (low === 'shut' || low === 'shutdown') {
          iface.up = false;
          return { output: `%LINK-5-CHANGED: Interface ${iface.name}, changed state to administratively down`, mode: 'config-if' };
        }
        if (low.startsWith('switchport mode ') && tokens[2]) {
          iface.mode = tokens[2].toLowerCase();
          return { output: '', mode: 'config-if' };
        }
        if (low.startsWith('switchport access vlan ') && tokens[3]) {
          const vid = Number(tokens[3]);
          iface.vlan = vid;
          if (!dev.vlans[vid]) dev.vlans[vid] = 'VLAN' + vid;
          return { output: '', mode: 'config-if' };
        }
      }
    }

    // Show & Diagnostic commands
    if (low === 'show ip int br' || low === 'show ip interface brief') {
      const lines = ['Interface              IP-Address      Mask            Status'];
      for (const i of dev.interfaces || []) {
        lines.push(
          `${i.name.padEnd(22)} ${(i.ip || 'unassigned').padEnd(15)} ${(i.mask || '-').padEnd(15)} ${i.up ? 'up/up' : 'admin down'}`
        );
      }
      return { output: lines.join('\n'), mode: dev._cli.priv ? 'priv' : 'exec' };
    }

    if (low === 'show ip route') {
      const lines = ['Codes: C - connected, S - static, O - OSPF'];
      for (const i of dev.interfaces || []) {
        if (i.ip && i.up) {
          const net = intToIp(subnetNetwork(i.ip, i.mask));
          lines.push(`C    ${net}/${maskPrefixLen(i.mask)} is directly connected, ${i.name}`);
        }
      }
      for (const r of dev.staticRoutes || []) {
        lines.push(`S    ${r.network}/${maskPrefixLen(r.mask)} via ${r.nextHop}`);
      }
      for (const o of dev.ospfNetworks || []) {
        lines.push(`O    ${o.network} (area ${o.area}) OSPF enabled`);
      }
      return { output: lines.join('\n'), mode: dev._cli.priv ? 'priv' : 'exec' };
    }

    if (low === 'show vlan br' || low === 'show vlan brief') {
      const lines = ['VLAN Name                             Ports'];
      for (const [vid, vname] of Object.entries(dev.vlans || { 1: 'default' })) {
        const ports = (dev.interfaces || [])
          .filter((i) => i.mode === 'access' && String(i.vlan) === String(vid))
          .map((i) => i.name)
          .join(', ');
        lines.push(`${String(vid).padEnd(4)} ${String(vname).padEnd(32)} ${ports}`);
      }
      return { output: lines.join('\n'), mode: dev._cli.priv ? 'priv' : 'exec' };
    }

    if (low === 'show spanning-tree') {
      const blocked = computeStpStates(topo);
      const lines = [`STP Status (${dev.name}): ${blocked.size} blocked loop link(s) in topology`];
      for (const l of topo.links || []) {
        if (l.a === dev.id || l.b === dev.id) {
          lines.push(`  Link ${l.id}: ${blocked.has(l.id) ? 'BLK (Alternate)' : 'FWD (Designated/Root)'}`);
        }
      }
      return { output: lines.join('\n'), mode: dev._cli.priv ? 'priv' : 'exec' };
    }

    if (low === 'show wireless') {
      const aps = (topo.devices || []).filter((d) => d.type === 'ap');
      const lines = ['AP -> Station RF Sightline Telemetry:'];
      for (const ap of aps) {
        lines.push(`AP ${ap.name} (Az=${ap.azimuth}°, BW=${ap.beamwidth}°, ${ap.freqGhz}GHz, ${ap.txPowerDbm}dBm+${ap.gainDbi}dBi):`);
        for (const st of (topo.devices || []).filter((d) => d.type === 'pc' && d.wirelessEnabled)) {
          const rf = evaluateRfSight(ap, st.x, st.y, st.heightM, topo.walls, topo.scaleMetersPerPx);
          lines.push(`  -> ${st.name}: ${rf.dist2dM}m | RSSI=${rf.rssiDbm} dBm (${rf.quality}) | WallLoss=${rf.wallLossDb}dB | LoS=${rf.losClear ? 'CLEAR' : 'BLOCKED'}`);
        }
      }
      return { output: lines.join('\n'), mode: dev._cli.priv ? 'priv' : 'exec' };
    }

    if (low === 'show run' || low === 'show running-config') {
      const lines = [`hostname ${dev.name}`, '!'];
      for (const i of dev.interfaces || []) {
        lines.push(`interface ${i.name}`);
        if (i.ip) lines.push(` ip address ${i.ip} ${i.mask}`);
        if (i.mode === 'access' || i.mode === 'trunk') lines.push(` switchport mode ${i.mode}`);
        if (i.mode === 'access') lines.push(` switchport access vlan ${i.vlan}`);
        lines.push(i.up ? ' no shutdown' : ' shutdown');
        lines.push('!');
      }
      return { output: lines.join('\n'), mode: dev._cli.priv ? 'priv' : 'exec' };
    }

    if ((low.startsWith('ping ') || low.startsWith('traceroute ')) && tokens[1]) {
      const res = simulatePacketPath(topo, dev.id, tokens[1], 'ICMP');
      if (low.startsWith('traceroute ')) {
        const lines = [`Tracing route to ${res.dstIp}:`];
        res.hops.forEach((h, idx) => lines.push(` ${idx + 1}  ${h.deviceName}  ${h.osi.l1}`));
        lines.push(res.ok ? 'Trace complete.' : `% ${res.reason}`);
        return { output: lines.join('\n'), mode: dev._cli.priv ? 'priv' : 'exec' };
      }
      return {
        output: res.ok
          ? `Sending 5, 100-byte ICMP Echos to ${res.dstIp}, timeout is 2 seconds:\n!!!!!\nSuccess rate is 100 percent (5/5), ${res.hops.length} hop(s)`
          : `Sending 5, 100-byte ICMP Echos to ${res.dstIp}:\n.....\nSuccess rate is 0 percent (0/5)\n% ${res.reason}`,
        mode: dev._cli.priv ? 'priv' : 'exec',
      };
    }

    return { output: `% Unknown or incomplete command: "${cmd}". Type "?" for help.`, mode: dev._cli.priv ? 'priv' : 'exec' };
  }

  /**
   * 5 Rich NetAcad / CCNA / RF Interactive Lab Templates
   */
  function getPresetLab(labKey) {
    if (labKey === 'rf_sight') {
      const t = createEmptyTopology('Lab 5: RF Lines, Angles & Line-of-Sight');
      t.lineMode = 'direct';
      t.showHeatmap = true;
      t.showSightlines = true;
      const r1 = createDevice({ id: 'r1', name: 'Core-R1', type: 'router', x: 140, y: 120 });
      r1.interfaces[0].ip = '10.10.1.1';
      r1.interfaces[0].mask = '255.255.255.0';
      const ap1 = createDevice({
        id: 'ap1', name: 'Sector-AP1', type: 'ap', x: 250, y: 220,
        azimuth: 25, beamwidth: 90, txPowerDbm: 22, gainDbi: 9, freqGhz: 5.0, heightM: 3.5,
      });
      ap1.interfaces[0].ip = '10.10.1.2';
      ap1.interfaces[0].mask = '255.255.255.0';
      const pc1 = createDevice({
        id: 'pc1', name: 'Hallway-Laptop', type: 'pc', x: 460, y: 250, wirelessEnabled: true, gateway: '10.10.1.1',
      });
      pc1.interfaces[0].ip = '10.10.1.50';
      pc1.interfaces[0].mask = '255.255.255.0';
      const pc2 = createDevice({
        id: 'pc2', name: 'Vault-Sensor', type: 'pc', x: 480, y: 420, wirelessEnabled: true, gateway: '10.10.1.1',
      });
      pc2.interfaces[0].ip = '10.10.1.51';
      pc2.interfaces[0].mask = '255.255.255.0';
      t.devices = [r1, ap1, pc1, pc2];
      t.links = [{ id: 'l1', a: 'r1', aIf: 'g0/0', b: 'ap1', bIf: 'g0/0', medium: 'Cat6' }];
      t.walls = [
        { id: 'w1', x1: 350, y1: 140, x2: 350, y2: 290, material: 'glass', lossDb: 4.5, heightM: 3.0 },
        { id: 'w2', x1: 340, y1: 310, x2: 530, y2: 330, material: 'concrete', lossDb: 12.5, heightM: 4.0 },
      ];
      return t;
    }

    if (labKey === 'vlan_stp') {
      const t = createEmptyTopology('Lab 2: VLANs, Trunks & STP Loop Guard');
      t.lineMode = 'orthogonal';
      const r1 = createDevice({ id: 'r1', name: 'R1-ROAS', type: 'router', x: 340, y: 90 });
      r1.interfaces[0].ip = '192.168.10.1';
      r1.interfaces[0].mask = '255.255.255.0';
      const sw1 = createDevice({ id: 'sw1', name: 'SW1-Root', type: 'switch', x: 210, y: 240 });
      const sw2 = createDevice({ id: 'sw2', name: 'SW2-Dist', type: 'switch', x: 470, y: 240 });
      sw1.interfaces[0].mode = 'trunk';
      sw1.interfaces[1].mode = 'trunk';
      sw1.interfaces[2].mode = 'trunk';
      sw2.interfaces[0].mode = 'trunk';
      sw2.interfaces[1].mode = 'trunk';
      sw1.interfaces[3].vlan = 10;
      sw2.interfaces[3].vlan = 10;
      const pc1 = createDevice({ id: 'pc1', name: 'PC-VLAN10-A', type: 'pc', x: 160, y: 400, gateway: '192.168.10.1' });
      pc1.interfaces[0].ip = '192.168.10.11';
      pc1.interfaces[0].mask = '255.255.255.0';
      const pc2 = createDevice({ id: 'pc2', name: 'PC-VLAN10-B', type: 'pc', x: 510, y: 400, gateway: '192.168.10.1' });
      pc2.interfaces[0].ip = '192.168.10.12';
      pc2.interfaces[0].mask = '255.255.255.0';
      t.devices = [r1, sw1, sw2, pc1, pc2];
      t.links = [
        { id: 'l1', a: 'r1', aIf: 'g0/0', b: 'sw1', bIf: 'fa0/1', medium: 'Cat6' },
        { id: 'l2', a: 'sw1', aIf: 'fa0/2', b: 'sw2', bIf: 'fa0/1', medium: 'Fiber-SMF' },
        { id: 'l3', a: 'sw1', aIf: 'fa0/3', b: 'sw2', bIf: 'fa0/2', medium: 'Fiber-SMF' },
        { id: 'l4', a: 'sw1', aIf: 'fa0/4', b: 'pc1', bIf: 'eth0', medium: 'Cat6' },
        { id: 'l5', a: 'sw2', aIf: 'fa0/4', b: 'pc2', bIf: 'eth0', medium: 'Cat6' },
      ];
      return t;
    }

    // Default: CCNA Enterprise OSPF Dual-Router Lab
    const t = createEmptyTopology('Lab 1: CCNA OSPF Multi-Hop Routing');
    t.lineMode = 'diagonal45';
    const pc1 = createDevice({ id: 'pc1', name: 'Branch-PC', type: 'pc', x: 110, y: 260, gateway: '192.168.1.1' });
    pc1.interfaces[0].ip = '192.168.1.10';
    pc1.interfaces[0].mask = '255.255.255.0';

    const sw1 = createDevice({ id: 'sw1', name: 'Branch-SW', type: 'switch', x: 240, y: 260 });
    const r1 = createDevice({
      id: 'r1', name: 'R1-Edge', type: 'router', x: 350, y: 180,
      ospfNetworks: [{ network: '10.0.0.0', wildcard: '0.0.0.3', area: '0' }],
    });
    r1.interfaces[0].ip = '192.168.1.1';
    r1.interfaces[0].mask = '255.255.255.0';
    r1.interfaces[1].ip = '10.0.0.1';
    r1.interfaces[1].mask = '255.255.255.252';

    const r2 = createDevice({
      id: 'r2', name: 'R2-Core', type: 'router', x: 500, y: 180,
      ospfNetworks: [{ network: '10.0.0.0', wildcard: '0.0.0.3', area: '0' }],
    });
    r2.interfaces[0].ip = '10.0.0.2';
    r2.interfaces[0].mask = '255.255.255.252';
    r2.interfaces[1].ip = '172.16.10.1';
    r2.interfaces[1].mask = '255.255.255.0';

    const srv = createDevice({ id: 'srv1', name: 'DC-Server', type: 'server', x: 590, y: 310, gateway: '172.16.10.1' });
    srv.interfaces[0].ip = '172.16.10.50';
    srv.interfaces[0].mask = '255.255.255.0';

    t.devices = [pc1, sw1, r1, r2, srv];
    t.links = [
      { id: 'l1', a: 'pc1', aIf: 'eth0', b: 'sw1', bIf: 'fa0/1', medium: 'Cat6' },
      { id: 'l2', a: 'sw1', aIf: 'fa0/2', b: 'r1', bIf: 'g0/0', medium: 'Cat6' },
      { id: 'l3', a: 'r1', aIf: 'g0/1', b: 'r2', bIf: 'g0/0', medium: 'Fiber-SMF' },
      { id: 'l4', a: 'r2', aIf: 'g0/1', b: 'srv1', bIf: 'eth0', medium: 'Cat6' },
    ];
    return t;
  }

  const API = {
    WALL_MATERIALS,
    ipToInt,
    intToIp,
    sameSubnet,
    wrapAngleDeg,
    segmentIntersection,
    directionalAntennaGainDb,
    evaluateRfSight,
    createEmptyTopology,
    createDevice,
    computeStpStates,
    simulatePacketPath,
    runIosCommand,
    getPresetLab,
  };

  root.GeminiPacketEngine = API;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = API;
  }
})(typeof window !== 'undefined' ? window : globalThis);
