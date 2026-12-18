import jdk.incubator.vector.FloatVector;
import jdk.incubator.vector.VectorOperators;
import jdk.incubator.vector.VectorSpecies;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.lang.foreign.Arena;
import java.lang.foreign.MemorySegment;
import java.lang.foreign.ValueLayout;
import java.nio.ByteOrder;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.*;
import java.util.stream.IntStream;

/**
 * Native-Speed Offline GGUF Local LLM Engine for Android ARMv8.2 (Java 25 + NEON Vector API).
 * Supports GGUF v2/v3, Llama/SmolLM2/Qwen2 architectures, F32/F16/Q4_0/Q8_0 tensors,
 * BPE & SentencePiece tokenization, RoPE (interleaved & NeoX), GQA, SwiGLU, and persistent NDJSON serving.
 */
public class LocalGgufEngine {
    static final VectorSpecies<Float> F_SPECIES = FloatVector.SPECIES_PREFERRED;
    static final ValueLayout.OfByte BYTE = ValueLayout.JAVA_BYTE;
    static final ValueLayout.OfShort SHORT_LE = ValueLayout.JAVA_SHORT_UNALIGNED.withOrder(ByteOrder.LITTLE_ENDIAN);
    static final ValueLayout.OfInt INT_LE = ValueLayout.JAVA_INT_UNALIGNED.withOrder(ByteOrder.LITTLE_ENDIAN);
    static final ValueLayout.OfLong LONG_LE = ValueLayout.JAVA_LONG_UNALIGNED.withOrder(ByteOrder.LITTLE_ENDIAN);
    static final ValueLayout.OfFloat FLOAT_LE = ValueLayout.JAVA_FLOAT_UNALIGNED.withOrder(ByteOrder.LITTLE_ENDIAN);
    static final ValueLayout.OfDouble DOUBLE_LE = ValueLayout.JAVA_DOUBLE_UNALIGNED.withOrder(ByteOrder.LITTLE_ENDIAN);

    static final int GGML_TYPE_F32 = 0;
    static final int GGML_TYPE_F16 = 1;
    static final int GGML_TYPE_Q4_0 = 2;
    static final int GGML_TYPE_Q8_0 = 8;

    record TensorInfo(String name, long[] dims, int type, long offset) {
        long numel() {
            long n = 1;
            for (long d : dims) n *= d;
            return n;
        }
    }

    static class GgufReader {
        final MemorySegment seg;
        long pos = 0;
        final Map<String, Object> meta = new HashMap<>();
        final Map<String, TensorInfo> tensors = new HashMap<>();
        long dataOffset;

        GgufReader(MemorySegment seg) {
            this.seg = seg;
            parse();
        }

        int readU32() { int v = seg.get(INT_LE, pos); pos += 4; return v; }
        long readU64() { long v = seg.get(LONG_LE, pos); pos += 8; return v; }
        float readF32() { float v = seg.get(FLOAT_LE, pos); pos += 4; return v; }
        double readF64() { double v = seg.get(DOUBLE_LE, pos); pos += 8; return v; }
        byte readU8() { byte v = seg.get(BYTE, pos); pos += 1; return v; }
        short readU16() { short v = seg.get(SHORT_LE, pos); pos += 2; return v; }

        String readString() {
            int len = (int) readU64();
            byte[] b = new byte[len];
            MemorySegment.copy(seg, BYTE, pos, b, 0, len);
            pos += len;
            return new String(b, StandardCharsets.UTF_8);
        }

        Object readValue(int vtype) {
            return switch (vtype) {
                case 0 -> readU8() & 0xFF;
                case 1 -> (int) readU8();
                case 2 -> readU16() & 0xFFFF;
                case 3 -> (int) readU16();
                case 4 -> Integer.toUnsignedLong(readU32());
                case 5 -> readU32();
                case 6 -> readF32();
                case 7 -> readU8() != 0;
                case 8 -> readString();
                case 9 -> {
                    int elemType = readU32();
                    int cnt = (int) readU64();
                    if (elemType == 8) {
                        String[] arr = new String[cnt];
                        for (int i = 0; i < cnt; i++) arr[i] = readString();
                        yield arr;
                    } else if (elemType == 6) {
                        float[] arr = new float[cnt];
                        for (int i = 0; i < cnt; i++) arr[i] = readF32();
                        yield arr;
                    } else if (elemType == 5 || elemType == 4) {
                        int[] arr = new int[cnt];
                        for (int i = 0; i < cnt; i++) arr[i] = readU32();
                        yield arr;
                    } else {
                        Object[] arr = new Object[cnt];
                        for (int i = 0; i < cnt; i++) arr[i] = readValue(elemType);
                        yield arr;
                    }
                }
                case 10, 11 -> readU64();
                case 12 -> readF64();
                default -> throw new IllegalArgumentException("Unsupported GGUF value type: " + vtype);
            };
        }

        void parse() {
            int magic = readU32();
            if (magic != 0x46554747) throw new IllegalArgumentException("Not a valid GGUF file");
            int version = readU32();
            if (version < 2 || version > 3) throw new IllegalArgumentException("Unsupported GGUF version: " + version);
            long tensorCount = readU64();
            long kvCount = readU64();
            for (long i = 0; i < kvCount; i++) {
                String k = readString();
                int vt = readU32();
                meta.put(k, readValue(vt));
            }
            for (long i = 0; i < tensorCount; i++) {
                String name = readString();
                int nDims = readU32();
                long[] dims = new long[nDims];
                for (int d = 0; d < nDims; d++) dims[d] = readU64();
                int type = readU32();
                long off = readU64();
                tensors.put(name, new TensorInfo(name, dims, type, off));
            }
            long align = getLong("general.alignment", 32L);
            dataOffset = ((pos + align - 1) / align) * align;
        }

        int getInt(String key, int def) {
            Object v = meta.get(key);
            return (v instanceof Number n) ? n.intValue() : def;
        }
        long getLong(String key, long def) {
            Object v = meta.get(key);
            return (v instanceof Number n) ? n.longValue() : def;
        }
        float getFloat(String key, float def) {
            Object v = meta.get(key);
            return (v instanceof Number n) ? n.floatValue() : def;
        }
        String getString(String key, String def) {
            Object v = meta.get(key);
            return (v instanceof String s) ? s : def;
        }
    }

    // --- Tokenizer (BPE + GPT-2 Byte Mapping + SentencePiece Fallback) ---
    static class Tokenizer {
        final String[] vocab;
        final Map<String, Integer> tokenToId = new HashMap<>();
        final Map<String, Integer> mergeRanks = new HashMap<>();
        final Map<String, Integer> specialTokens = new HashMap<>();
        final float[] scores;
        final boolean isGpt2ByteBpe;
        final int bosId, eosId;
        final int[] byteToUni = new int[256];
        final Map<Character, Byte> uniToByte = new HashMap<>();

        Tokenizer(GgufReader r) {
            this.vocab = (String[]) r.meta.get("tokenizer.ggml.tokens");
            if (vocab == null) throw new IllegalStateException("GGUF missing tokenizer.ggml.tokens");
            for (int i = 0; i < vocab.length; i++) {
                tokenToId.put(vocab[i], i);
                if ((vocab[i].startsWith("<|") && vocab[i].endsWith("|>")) || vocab[i].equals("<s>") || vocab[i].equals("</s>")) {
                    specialTokens.put(vocab[i], i);
                }
            }
            Object mergesObj = r.meta.get("tokenizer.ggml.merges");
            if (mergesObj instanceof String[] merges) {
                for (int i = 0; i < merges.length; i++) mergeRanks.put(merges[i], i);
            }
            Object scoresObj = r.meta.get("tokenizer.ggml.scores");
            this.scores = (scoresObj instanceof float[] fs) ? fs : null;
            String model = r.getString("tokenizer.ggml.model", "gpt2");
            this.isGpt2ByteBpe = model.equals("gpt2") || !mergeRanks.isEmpty();
            this.bosId = r.getInt("tokenizer.ggml.bos_token_id", -1);
            this.eosId = r.getInt("tokenizer.ggml.eos_token_id", 0);
            initGpt2ByteMaps();
        }

        void initGpt2ByteMaps() {
            boolean[] direct = new boolean[256];
            for (int b = 33; b <= 126; b++) direct[b] = true;
            for (int b = 161; b <= 172; b++) direct[b] = true;
            for (int b = 174; b <= 255; b++) direct[b] = true;
            int n = 0;
            for (int b = 0; b < 256; b++) {
                int cp = direct[b] ? b : (256 + n++);
                byteToUni[b] = cp;
                uniToByte.put((char) cp, (byte) b);
            }
        }

        int[] encode(String text) {
            List<Integer> out = new ArrayList<>();
            // Split around special tokens like <|im_start|>, <|im_end|>
            int idx = 0;
            while (idx < text.length()) {
                int bestPos = text.length();
                String bestTok = null;
                for (String sp : specialTokens.keySet()) {
                    if (sp.length() < 3) continue;
                    int p = text.indexOf(sp, idx);
                    if (p != -1 && p < bestPos) {
                        bestPos = p;
                        bestTok = sp;
                    }
                }
                if (bestPos > idx) {
                    encodeChunk(text.substring(idx, bestPos), out);
                }
                if (bestTok != null) {
                    out.add(specialTokens.get(bestTok));
                    idx = bestPos + bestTok.length();
                } else {
                    break;
                }
            }
            int[] arr = new int[out.size()];
            for (int i = 0; i < arr.length; i++) arr[i] = out.get(i);
            return arr;
        }

        void encodeChunk(String chunk, List<Integer> out) {
            if (isGpt2ByteBpe && !mergeRanks.isEmpty()) {
                byte[] utf8 = chunk.getBytes(StandardCharsets.UTF_8);
                List<String> syms = new ArrayList<>(utf8.length);
                for (byte b : utf8) syms.add(String.valueOf((char) byteToUni[b & 0xFF]));
                while (syms.size() >= 2) {
                    int bestRank = Integer.MAX_VALUE;
                    int bestIdx = -1;
                    for (int i = 0; i < syms.size() - 1; i++) {
                        Integer rank = mergeRanks.get(syms.get(i) + " " + syms.get(i + 1));
                        if (rank != null && rank < bestRank) {
                            bestRank = rank;
                            bestIdx = i;
                        }
                    }
                    if (bestIdx == -1) break;
                    syms.set(bestIdx, syms.get(bestIdx) + syms.get(bestIdx + 1));
                    syms.remove(bestIdx + 1);
                }
                for (String s : syms) {
                    Integer id = tokenToId.get(s);
                    if (id != null) out.add(id);
                }
            } else {
                // SentencePiece / greedy longest match fallback
                String s = chunk.replace(" ", "\u2581");
                int i = 0;
                while (i < s.length()) {
                    int matched = -1;
                    int matchLen = 1;
                    int maxL = Math.min(24, s.length() - i);
                    for (int l = maxL; l >= 1; l--) {
                        Integer id = tokenToId.get(s.substring(i, i + l));
                        if (id != null) { matched = id; matchLen = l; break; }
                    }
                    if (matched != -1) out.add(matched);
                    i += matchLen;
                }
            }
        }

        String decodeToken(int id) {
            if (id < 0 || id >= vocab.length) return "";
            String tok = vocab[id];
            if (specialTokens.containsKey(tok)) return "";
            if (isGpt2ByteBpe) {
                byte[] buf = new byte[tok.length()];
                int n = 0;
                boolean allMapped = true;
                for (int i = 0; i < tok.length(); i++) {
                    Byte b = uniToByte.get(tok.charAt(i));
                    if (b == null) { allMapped = false; break; }
                    buf[n++] = b;
                }
                if (allMapped) return new String(buf, 0, n, StandardCharsets.UTF_8);
            }
            return tok.replace("\u2581", " ");
        }
    }

    // --- Transformer Model & ARMv8 NEON SIMD Kernels ---
    static class Transformer {
        final MemorySegment seg;
        final long dataBase;
        final String arch;
        final boolean isNeoxRope;
        final int dim, hiddenDim, nLayers, nHeads, nKvHeads, headSize, kvDim, vocabSize, maxSeq;
        final float rmsEps, ropeTheta;
        final Tokenizer tok;
        final String chatStyle;

        final TensorInfo tokEmbd, outputNorm, outputWeight;
        final TensorInfo[] attnNorm, wq, wk, wv, wo, bq, bk, bv, ffnNorm, w1, w2, w3;

        // Reusable activation & KV-cache buffers
        final float[] x, xb, xb2, q, k, v, att, hb, hb2, logits;
        final float[][] keyCache, valCache;
        final float[] cosTab, sinTab;

        Transformer(GgufReader r, int seqCap) {
            this.seg = r.seg;
            this.dataBase = r.dataOffset;
            this.arch = r.getString("general.architecture", "llama");
            this.isNeoxRope = arch.equals("qwen2");
            this.nLayers = r.getInt(arch + ".block_count", 1);
            this.dim = r.getInt(arch + ".embedding_length", 64);
            this.hiddenDim = r.getInt(arch + ".feed_forward_length", dim * 2);
            this.nHeads = r.getInt(arch + ".attention.head_count", 4);
            this.nKvHeads = r.getInt(arch + ".attention.head_count_kv", nHeads);
            this.headSize = dim / nHeads;
            this.kvDim = nKvHeads * headSize;
            this.rmsEps = r.getFloat(arch + ".attention.layer_norm_rms_epsilon", 1e-5f);
            this.ropeTheta = r.getFloat(arch + ".rope.freq_base", isNeoxRope ? 1000000.0f : 10000.0f);
            this.maxSeq = Math.min(r.getInt(arch + ".context_length", 1024), seqCap);
            this.tok = new Tokenizer(r);
            this.vocabSize = tok.vocab.length;

            String tpl = r.getString("tokenizer.chat_template", "");
            if (tpl.contains("<|im_start|>") || tok.tokenToId.containsKey("<|im_start|>")) {
                this.chatStyle = "chatml";
            } else if (tpl.contains("<|start_header_id|>") || tok.tokenToId.containsKey("<|start_header_id|>")) {
                this.chatStyle = "llama3";
            } else {
                this.chatStyle = "plain";
            }

            this.tokEmbd = req(r, "token_embd.weight");
            this.outputNorm = req(r, "output_norm.weight");
            this.outputWeight = r.tensors.getOrDefault("output.weight", tokEmbd);

            attnNorm = new TensorInfo[nLayers];
            wq = new TensorInfo[nLayers]; wk = new TensorInfo[nLayers];
            wv = new TensorInfo[nLayers]; wo = new TensorInfo[nLayers];
            bq = new TensorInfo[nLayers]; bk = new TensorInfo[nLayers]; bv = new TensorInfo[nLayers];
            ffnNorm = new TensorInfo[nLayers];
            w1 = new TensorInfo[nLayers]; w2 = new TensorInfo[nLayers]; w3 = new TensorInfo[nLayers];

            for (int l = 0; l < nLayers; l++) {
                String p = "blk." + l + ".";
                attnNorm[l] = req(r, p + "attn_norm.weight");
                wq[l] = req(r, p + "attn_q.weight");
                wk[l] = req(r, p + "attn_k.weight");
                wv[l] = req(r, p + "attn_v.weight");
                wo[l] = req(r, p + "attn_output.weight");
                bq[l] = r.tensors.get(p + "attn_q.bias");
                bk[l] = r.tensors.get(p + "attn_k.bias");
                bv[l] = r.tensors.get(p + "attn_v.bias");
                ffnNorm[l] = req(r, p + "ffn_norm.weight");
                w1[l] = req(r, p + "ffn_gate.weight");
                w2[l] = req(r, p + "ffn_down.weight");
                w3[l] = req(r, p + "ffn_up.weight");
            }

            x = new float[dim]; xb = new float[dim]; xb2 = new float[dim];
            q = new float[dim]; k = new float[kvDim]; v = new float[kvDim];
            att = new float[nHeads * maxSeq];
            hb = new float[hiddenDim]; hb2 = new float[hiddenDim];
            logits = new float[vocabSize];
            keyCache = new float[nLayers][maxSeq * kvDim];
            valCache = new float[nLayers][maxSeq * kvDim];

            // Precompute RoPE sin/cos tables
            int half = headSize / 2;
            cosTab = new float[maxSeq * half];
            sinTab = new float[maxSeq * half];
            for (int pos = 0; pos < maxSeq; pos++) {
                for (int i = 0; i < half; i++) {
                    double freq = 1.0 / Math.pow(ropeTheta, (2.0 * i) / headSize);
                    double ang = pos * freq;
                    cosTab[pos * half + i] = (float) Math.cos(ang);
                    sinTab[pos * half + i] = (float) Math.sin(ang);
                }
            }
        }

        static TensorInfo req(GgufReader r, String name) {
            TensorInfo t = r.tensors.get(name);
            if (t == null) throw new IllegalStateException("Missing GGUF tensor: " + name);
            return t;
        }

        long rowBytes(int type, int cols) {
            return switch (type) {
                case GGML_TYPE_F32 -> (long) cols * 4L;
                case GGML_TYPE_F16 -> (long) cols * 2L;
                case GGML_TYPE_Q4_0 -> (long) (cols / 32) * 18L;
                case GGML_TYPE_Q8_0 -> (long) (cols / 32) * 34L;
                default -> throw new IllegalArgumentException("Unsupported ggml type: " + type);
            };
        }

        void dequantRow(TensorInfo t, int row, float[] dst, int cols) {
            long off = dataBase + t.offset + (long) row * rowBytes(t.type, cols);
            switch (t.type) {
                case GGML_TYPE_F32 -> {
                    for (int j = 0; j < cols; j++) dst[j] = seg.get(FLOAT_LE, off + j * 4L);
                }
                case GGML_TYPE_F16 -> {
                    for (int j = 0; j < cols; j++) dst[j] = Float.float16ToFloat(seg.get(SHORT_LE, off + j * 2L));
                }
                case GGML_TYPE_Q8_0 -> {
                    int nb = cols / 32;
                    for (int b = 0; b < nb; b++) {
                        long bo = off + b * 34L;
                        float s = Float.float16ToFloat(seg.get(SHORT_LE, bo));
                        int base = b * 32;
                        for (int j = 0; j < 32; j++) dst[base + j] = s * seg.get(BYTE, bo + 2 + j);
                    }
                }
                case GGML_TYPE_Q4_0 -> {
                    int nb = cols / 32;
                    for (int b = 0; b < nb; b++) {
                        long bo = off + b * 18L;
                        float s = Float.float16ToFloat(seg.get(SHORT_LE, bo));
                        int base = b * 32;
                        for (int j = 0; j < 16; j++) {
                            int qv = seg.get(BYTE, bo + 2 + j) & 0xFF;
                            dst[base + j] = s * ((qv & 0x0F) - 8);
                            dst[base + 16 + j] = s * (((qv >>> 4) & 0x0F) - 8);
                        }
                    }
                }
                default -> throw new IllegalArgumentException("Unsupported tensor type " + t.type);
            }
        }

        float dotRowSimd(TensorInfo t, int row, float[] vec, int cols) {
            long off = dataBase + t.offset + (long) row * rowBytes(t.type, cols);
            int step = F_SPECIES.length();
            return switch (t.type) {
                case GGML_TYPE_F32 -> {
                    FloatVector acc = FloatVector.zero(F_SPECIES);
                    int j = 0;
                    int bound = F_SPECIES.loopBound(cols);
                    for (; j < bound; j += step) {
                        FloatVector wv = FloatVector.fromMemorySegment(F_SPECIES, seg, off + j * 4L, ByteOrder.LITTLE_ENDIAN);
                        FloatVector xv = FloatVector.fromArray(F_SPECIES, vec, j);
                        acc = wv.fma(xv, acc);
                    }
                    float sum = acc.reduceLanes(VectorOperators.ADD);
                    for (; j < cols; j++) sum += seg.get(FLOAT_LE, off + j * 4L) * vec[j];
                    yield sum;
                }
                case GGML_TYPE_F16 -> {
                    float sum = 0f;
                    for (int j = 0; j < cols; j++) {
                        sum += Float.float16ToFloat(seg.get(SHORT_LE, off + j * 2L)) * vec[j];
                    }
                    yield sum;
                }
                case GGML_TYPE_Q8_0 -> {
                    float total = 0f;
                    int nb = cols / 32;
                    for (int b = 0; b < nb; b++) {
                        long bo = off + b * 34L;
                        float scale = Float.float16ToFloat(seg.get(SHORT_LE, bo));
                        int base = b * 32;
                        float bsum = 0f;
                        for (int j = 0; j < 32; j += 4) {
                            bsum += seg.get(BYTE, bo + 2 + j) * vec[base + j]
                                  + seg.get(BYTE, bo + 3 + j) * vec[base + j + 1]
                                  + seg.get(BYTE, bo + 4 + j) * vec[base + j + 2]
                                  + seg.get(BYTE, bo + 5 + j) * vec[base + j + 3];
                        }
                        total += scale * bsum;
                    }
                    yield total;
                }
                case GGML_TYPE_Q4_0 -> {
                    float total = 0f;
                    int nb = cols / 32;
                    for (int b = 0; b < nb; b++) {
                        long bo = off + b * 18L;
                        float scale = Float.float16ToFloat(seg.get(SHORT_LE, bo));
                        int base = b * 32;
                        float bsum = 0f;
                        for (int j = 0; j < 16; j++) {
                            int qv = seg.get(BYTE, bo + 2 + j) & 0xFF;
                            bsum += ((qv & 0x0F) - 8) * vec[base + j]
                                  + (((qv >>> 4) & 0x0F) - 8) * vec[base + 16 + j];
                        }
                        total += scale * bsum;
                    }
                    yield total;
                }
                default -> throw new IllegalArgumentException("Unsupported matmul type: " + t.type);
            };
        }

        void matmul(float[] out, float[] vec, TensorInfo w, int rows, int cols) {
            if (rows >= 64) {
                IntStream.range(0, rows).parallel().forEach(r -> out[r] = dotRowSimd(w, r, vec, cols));
            } else {
                for (int r = 0; r < rows; r++) out[r] = dotRowSimd(w, r, vec, cols);
            }
        }

        void addBias(float[] dst, TensorInfo bias, int n) {
            if (bias == null) return;
            long off = dataBase + bias.offset;
            if (bias.type == GGML_TYPE_F32) {
                for (int i = 0; i < n; i++) dst[i] += seg.get(FLOAT_LE, off + i * 4L);
            } else if (bias.type == GGML_TYPE_F16) {
                for (int i = 0; i < n; i++) dst[i] += Float.float16ToFloat(seg.get(SHORT_LE, off + i * 2L));
            }
        }

        void rmsNorm(float[] out, float[] in, TensorInfo w) {
            float ss = 0f;
            for (int i = 0; i < dim; i++) ss += in[i] * in[i];
            float inv = 1.0f / (float) Math.sqrt(ss / dim + rmsEps);
            long off = dataBase + w.offset;
            if (w.type == GGML_TYPE_F32) {
                for (int i = 0; i < dim; i++) out[i] = in[i] * inv * seg.get(FLOAT_LE, off + i * 4L);
            } else {
                for (int i = 0; i < dim; i++) out[i] = in[i] * inv * Float.float16ToFloat(seg.get(SHORT_LE, off + i * 2L));
            }
        }

        void applyRope(float[] vec, int nH, int pos) {
            int half = headSize / 2;
            int tabOff = pos * half;
            for (int h = 0; h < nH; h++) {
                int base = h * headSize;
                for (int i = 0; i < half; i++) {
                    float c = cosTab[tabOff + i];
                    float s = sinTab[tabOff + i];
                    int i0 = isNeoxRope ? (base + i) : (base + 2 * i);
                    int i1 = isNeoxRope ? (base + i + half) : (base + 2 * i + 1);
                    float v0 = vec[i0], v1 = vec[i1];
                    vec[i0] = v0 * c - v1 * s;
                    vec[i1] = v0 * s + v1 * c;
                }
            }
        }

        float[] forward(int token, int pos, boolean computeLogits) {
            dequantRow(tokEmbd, token, x, dim);
            int kvMul = nHeads / nKvHeads;
            float invSqrtHead = 1.0f / (float) Math.sqrt(headSize);

            for (int l = 0; l < nLayers; l++) {
                rmsNorm(xb, x, attnNorm[l]);
                matmul(q, xb, wq[l], dim, dim);
                matmul(k, xb, wk[l], kvDim, dim);
                matmul(v, xb, wv[l], kvDim, dim);
                addBias(q, bq[l], dim);
                addBias(k, bk[l], kvDim);
                addBias(v, bv[l], kvDim);

                applyRope(q, nHeads, pos);
                applyRope(k, nKvHeads, pos);

                System.arraycopy(k, 0, keyCache[l], pos * kvDim, kvDim);
                System.arraycopy(v, 0, valCache[l], pos * kvDim, kvDim);

                final int layer = l;
                IntStream.range(0, nHeads).parallel().forEach(h -> {
                    int qOff = h * headSize;
                    int attOff = h * maxSeq;
                    int kvH = h / kvMul;
                    float maxScore = Float.NEGATIVE_INFINITY;
                    for (int t = 0; t <= pos; t++) {
                        int kOff = t * kvDim + kvH * headSize;
                        float score = 0f;
                        for (int i = 0; i < headSize; i++) score += q[qOff + i] * keyCache[layer][kOff + i];
                        score *= invSqrtHead;
                        att[attOff + t] = score;
                        if (score > maxScore) maxScore = score;
                    }
                    float sumExp = 0f;
                    for (int t = 0; t <= pos; t++) {
                        float e = (float) Math.exp(att[attOff + t] - maxScore);
                        att[attOff + t] = e;
                        sumExp += e;
                    }
                    float invSum = 1.0f / sumExp;
                    for (int i = 0; i < headSize; i++) xb[qOff + i] = 0f;
                    for (int t = 0; t <= pos; t++) {
                        float wAtt = att[attOff + t] * invSum;
                        int vOff = t * kvDim + kvH * headSize;
                        for (int i = 0; i < headSize; i++) xb[qOff + i] += wAtt * valCache[layer][vOff + i];
                    }
                });

                matmul(xb2, xb, wo[l], dim, dim);
                for (int i = 0; i < dim; i++) x[i] += xb2[i];

                rmsNorm(xb, x, ffnNorm[l]);
                matmul(hb, xb, w1[l], hiddenDim, dim);
                matmul(hb2, xb, w3[l], hiddenDim, dim);
                for (int i = 0; i < hiddenDim; i++) {
                    float val = hb[i];
                    val = val / (1.0f + (float) Math.exp(-val)); // SiLU
                    hb[i] = val * hb2[i];
                }
                matmul(xb, hb, w2[l], dim, hiddenDim);
                for (int i = 0; i < dim; i++) x[i] += xb[i];
            }

            if (!computeLogits) return logits;
            rmsNorm(x, x, outputNorm);
            matmul(logits, x, outputWeight, vocabSize, dim);
            return logits;
        }

        int sample(float[] logits, float temp, float topP, Random rng) {
            if (temp <= 0.05f) {
                int best = 0;
                for (int i = 1; i < logits.length; i++) if (logits[i] > logits[best]) best = i;
                return best;
            }
            // Fast Top-K (40) + Top-P nucleus sampling for clean, coherent local generation
            int k = Math.min(40, logits.length);
            int[] topIdx = new int[k];
            float[] topVal = new float[k];
            Arrays.fill(topVal, Float.NEGATIVE_INFINITY);
            for (int i = 0; i < logits.length; i++) {
                float v = logits[i];
                if (v > topVal[k - 1]) {
                    int p = k - 1;
                    while (p > 0 && v > topVal[p - 1]) {
                        topVal[p] = topVal[p - 1];
                        topIdx[p] = topIdx[p - 1];
                        p--;
                    }
                    topVal[p] = v;
                    topIdx[p] = i;
                }
            }
            float maxL = topVal[0];
            float[] probs = new float[k];
            float sum = 0f;
            for (int i = 0; i < k; i++) {
                float e = (float) Math.exp((topVal[i] - maxL) / temp);
                probs[i] = e;
                sum += e;
            }
            // Nucleus cutoff
            float cutoff = sum * Math.min(Math.max(topP, 0.1f), 1.0f);
            float cum = 0f;
            int last = k - 1;
            for (int i = 0; i < k; i++) {
                cum += probs[i];
                if (cum >= cutoff) { last = i; break; }
            }
            float r = rng.nextFloat() * cum;
            float acc = 0f;
            for (int i = 0; i <= last; i++) {
                acc += probs[i];
                if (acc >= r) return topIdx[i];
            }
            return topIdx[last];
        }

        String formatPrompt(String system, String user) {
            if (chatStyle.equals("chatml")) {
                return "<|im_start|>system\n" + system + "<|im_end|>\n<|im_start|>user\n" + user + "<|im_end|>\n<|im_start|>assistant\n";
            }
            if (chatStyle.equals("llama3")) {
                return "<|begin_of_text|><|start_header_id|>system<|end_header_id|>\n\n" + system
                     + "<|eot_id|><|start_header_id|>user<|end_header_id|>\n\n" + user
                     + "<|eot_id|><|start_header_id|>assistant<|end_header_id|>\n\n";
            }
            return (system.isEmpty() ? "" : (system + "\n\n")) + "User: " + user + "\nAssistant:";
        }

        Map<String, Object> generate(String system, String user, int maxTokens, float temp) {
            String formatted = formatPrompt(system, user);
            int[] promptToks = tok.encode(formatted);
            if (promptToks.length == 0) promptToks = new int[]{Math.max(0, tok.bosId)};
            int maxPrompt = Math.max(1, maxSeq - Math.max(16, maxTokens));
            if (promptToks.length > maxPrompt) {
                promptToks = Arrays.copyOfRange(promptToks, promptToks.length - maxPrompt, promptToks.length);
            }

            long t0 = System.nanoTime();
            int pos = 0;
            int token = promptToks[0];
            for (int i = 0; i < promptToks.length - 1; i++) {
                forward(promptToks[i], pos++, false);
            }
            token = promptToks[promptToks.length - 1];
            long tPrefillEnd = System.nanoTime();

            Set<Integer> stopIds = new HashSet<>();
            stopIds.add(tok.eosId);
            for (String s : List.of("<|im_end|>", "<|eot_id|>", "<|endoftext|>", "</s>")) {
                Integer id = tok.tokenToId.get(s);
                if (id != null) stopIds.add(id);
            }

            Random rng = new Random(42 + System.nanoTime());
            StringBuilder sb = new StringBuilder();
            int genCount = 0;
            for (int step = 0; step < maxTokens && pos < maxSeq - 1; step++) {
                float[] lg = forward(token, pos++, true);
                int next = sample(lg, temp, 0.9f, rng);
                if (stopIds.contains(next)) break;
                sb.append(tok.decodeToken(next));
                token = next;
                genCount++;
            }
            long tEnd = System.nanoTime();
            double decodeSec = Math.max((tEnd - tPrefillEnd) / 1e9, 1e-6);
            double totalMs = (tEnd - t0) / 1e6;
            double prefillMs = (tPrefillEnd - t0) / 1e6;

            Map<String, Object> res = new LinkedHashMap<>();
            res.put("text", sb.toString().trim());
            res.put("prompt_tokens", promptToks.length);
            res.put("generated_tokens", genCount);
            res.put("prefill_ms", Math.round(prefillMs * 10.0) / 10.0);
            res.put("total_ms", Math.round(totalMs * 10.0) / 10.0);
            res.put("tok_per_sec", Math.round((genCount / decodeSec) * 100.0) / 100.0);
            return res;
        }
    }

    static String jsonEsc(String s) {
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"' -> sb.append("\\\"");
                case '\\' -> sb.append("\\\\");
                case '\n' -> sb.append("\\n");
                case '\r' -> sb.append("\\r");
                case '\t' -> sb.append("\\t");
                default -> {
                    if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
                    else sb.append(c);
                }
            }
        }
        return sb.append('"').toString();
    }

    static String extractJsonStr(String line, String key, String def) {
        String pat = "\"" + key + "\"";
        int idx = 0;
        while ((idx = line.indexOf(pat, idx)) != -1) {
            int i = idx + pat.length();
            while (i < line.length() && (line.charAt(i) == ' ' || line.charAt(i) == '\t')) i++;
            if (i < line.length() && line.charAt(i) == ':') {
                i++;
                while (i < line.length() && (line.charAt(i) == ' ' || line.charAt(i) == '\t')) i++;
                if (i < line.length() && line.charAt(i) == '"') {
                    i++;
                    StringBuilder sb = new StringBuilder();
                    while (i < line.length()) {
                        char c = line.charAt(i++);
                        if (c == '\\' && i < line.length()) {
                            char n = line.charAt(i++);
                            if (n == 'n') sb.append('\n');
                            else if (n == 'r') sb.append('\r');
                            else if (n == 't') sb.append('\t');
                            else if (n == 'u' && i + 4 <= line.length()) {
                                try {
                                    sb.append((char) Integer.parseInt(line.substring(i, i + 4), 16));
                                    i += 4;
                                } catch (Exception e) {
                                    sb.append('u');
                                }
                            } else sb.append(n);
                        } else if (c == '"') {
                            break;
                        } else {
                            sb.append(c);
                        }
                    }
                    return sb.toString();
                }
            }
            idx += pat.length();
        }
        return def;
    }

    static double extractJsonNum(String line, String key, double def) {
        String pat = "\"" + key + "\":";
        int i = line.indexOf(pat);
        if (i == -1) return def;
        i += pat.length();
        while (i < line.length() && line.charAt(i) == ' ') i++;
        int j = i;
        while (j < line.length() && (Character.isDigit(line.charAt(j)) || line.charAt(j) == '.' || line.charAt(j) == '-')) j++;
        try { return Double.parseDouble(line.substring(i, j)); } catch (Exception e) { return def; }
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("Usage: java --add-modules jdk.incubator.vector LocalGgufEngine <model.gguf> [--serve | --prompt <text>]");
            System.exit(1);
        }
        Path modelPath = Path.of(args[0]);
        long tLoad = System.nanoTime();
        try (FileChannel fc = FileChannel.open(modelPath, StandardOpenOption.READ); Arena arena = Arena.ofShared()) {
            MemorySegment seg = fc.map(FileChannel.MapMode.READ_ONLY, 0, fc.size(), arena);
            GgufReader reader = new GgufReader(seg);
            Transformer model = new Transformer(reader, 1024);
            double loadMs = Math.round(((System.nanoTime() - tLoad) / 1e6) * 10.0) / 10.0;

            boolean serve = args.length >= 2 && args[1].equals("--serve");
            if (serve) {
                System.out.printf(Locale.US,
                    "{\"status\":\"ready\",\"arch\":%s,\"layers\":%d,\"dim\":%d,\"vocab\":%d,\"chat_style\":%s,\"simd_lanes\":%d,\"load_ms\":%.1f}\n",
                    jsonEsc(model.arch), model.nLayers, model.dim, model.vocabSize, jsonEsc(model.chatStyle), F_SPECIES.length(), loadMs);
                System.out.flush();

                BufferedReader br = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
                String line;
                while ((line = br.readLine()) != null) {
                    if (line.isBlank()) continue;
                    if (line.contains("\"cmd\":\"quit\"")) break;
                    String prompt = extractJsonStr(line, "prompt", "");
                    String system = extractJsonStr(line, "system", "You are a helpful offline mobile DFIR and 5G engineering assistant.");
                    int maxTok = (int) extractJsonNum(line, "max_tokens", 128);
                    float temp = (float) extractJsonNum(line, "temperature", 0.5);
                    Map<String, Object> out = model.generate(system, prompt, maxTok, temp);
                    System.out.printf(Locale.US,
                        "{\"status\":\"ok\",\"text\":%s,\"prompt_tokens\":%d,\"generated_tokens\":%d,\"prefill_ms\":%.1f,\"total_ms\":%.1f,\"tok_per_sec\":%.2f}\n",
                        jsonEsc((String) out.get("text")),
                        (int) out.get("prompt_tokens"),
                        (int) out.get("generated_tokens"),
                        (double) out.get("prefill_ms"),
                        (double) out.get("total_ms"),
                        (double) out.get("tok_per_sec"));
                    System.out.flush();
                }
            } else {
                String prompt = args.length >= 3 && args[1].equals("--prompt") ? args[2] : "Hello! Who are you?";
                Map<String, Object> out = model.generate("You are a concise offline assistant.", prompt, 64, 0.3f);
                System.out.printf(Locale.US,
                    "{\"status\":\"ok\",\"arch\":%s,\"load_ms\":%.1f,\"text\":%s,\"generated_tokens\":%d,\"tok_per_sec\":%.2f}\n",
                    jsonEsc(model.arch), loadMs, jsonEsc((String) out.get("text")),
                    (int) out.get("generated_tokens"), (double) out.get("tok_per_sec"));
            }
        }
    }
}
