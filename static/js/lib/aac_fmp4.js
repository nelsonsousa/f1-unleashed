

(function (root) {
    'use strict';

    var RATES = [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050,
                 16000, 12000, 11025, 8000, 7350];
    var SAMPLES_PER_FRAME = 1024;

    function u16(n) { return [(n >> 8) & 0xff, n & 0xff]; }
    function u32(n) { return [(n >>> 24) & 0xff, (n >>> 16) & 0xff, (n >>> 8) & 0xff, n & 0xff]; }
    function str(s) { var a = []; for (var i = 0; i < s.length; i++) a.push(s.charCodeAt(i)); return a; }
    function concat(arrays) {
        var len = 0, i;
        for (i = 0; i < arrays.length; i++) len += arrays[i].length;
        var out = new Uint8Array(len), off = 0;
        for (i = 0; i < arrays.length; i++) { out.set(arrays[i], off); off += arrays[i].length; }
        return out;
    }

    function box(type) {
        var payload = [], i;
        for (i = 1; i < arguments.length; i++) {
            var p = arguments[i];
            for (var j = 0; j < p.length; j++) payload.push(p[j]);
        }
        var size = 8 + payload.length;
        return u32(size).concat(str(type)).concat(payload);
    }

    function audioSpecificConfig(aot, freqIndex, channels) {

        var b0 = (aot << 3) | (freqIndex >> 1);
        var b1 = ((freqIndex & 1) << 7) | (channels << 3);
        return [b0 & 0xff, b1 & 0xff];
    }
    function descriptor(tag, payload) {

        return [tag, payload.length].concat(payload);
    }
    function esdsBox(cfg) {
        var asc = audioSpecificConfig(cfg.aot, cfg.freqIndex, cfg.channels);
        var dsi = descriptor(0x05, asc);
        var dcd = descriptor(0x04,
            [0x40,
             0x15]
            .concat([0x00, 0x00, 0x00])
            .concat(u32(0))
            .concat(u32(0))
            .concat(dsi));
        var sl = descriptor(0x06, [0x02]);
        var es = descriptor(0x03, u16(0).concat([0x00]).concat(dcd).concat(sl));
        return box('esds', u32(0), es);
    }
    function mp4aBox(cfg) {
        var inner = [0, 0, 0, 0, 0, 0]
            .concat(u16(1))
            .concat([0, 0, 0, 0, 0, 0, 0, 0])
            .concat(u16(cfg.channels))
            .concat(u16(16))
            .concat([0, 0, 0, 0])
            .concat(u16(cfg.sampleRate))
            .concat([0, 0]);
        return box('mp4a', inner, esdsBox(cfg));
    }
    function stblBox(cfg) {
        var stsd = box('stsd', u32(0), u32(1), mp4aBox(cfg));
        var stts = box('stts', u32(0), u32(0));
        var stsc = box('stsc', u32(0), u32(0));
        var stsz = box('stsz', u32(0), u32(0), u32(0));
        var stco = box('stco', u32(0), u32(0));
        return box('stbl', stsd, stts, stsc, stsz, stco);
    }
    function buildInit(cfg) {
        var ts = cfg.sampleRate;
        var ftyp = box('ftyp', str('isom'), u32(1), str('isom'), str('iso5'), str('dash'));
        var mvhd = box('mvhd', u32(0), u32(0), u32(0), u32(ts), u32(0),
            u32(0x00010000), u16(0x0100), u16(0),
            u32(0), u32(0),
            u32(0x00010000), u32(0), u32(0),
            u32(0), u32(0x00010000), u32(0),
            u32(0), u32(0), u32(0x40000000),
            u32(0), u32(0), u32(0), u32(0), u32(0), u32(0),
            u32(2));
        var tkhd = box('tkhd', [0, 0, 0, 7], u32(0), u32(0), u32(1), u32(0), u32(0),
            u32(0), u32(0), u16(0), u16(0), u16(0x0100), u16(0),
            u32(0x00010000), u32(0), u32(0),
            u32(0), u32(0x00010000), u32(0),
            u32(0), u32(0), u32(0x40000000),
            u32(0), u32(0));
        var mdhd = box('mdhd', u32(0), u32(0), u32(0), u32(ts), u32(0), u16(0x55c4), u16(0));
        var hdlr = box('hdlr', u32(0), u32(0), str('soun'), u32(0), u32(0), u32(0), str('SoundHandler\0'));
        var smhd = box('smhd', u32(0), u32(0));
        var dref = box('dref', u32(0), u32(1), box('url ', [0, 0, 0, 1]));
        var dinf = box('dinf', dref);
        var minf = box('minf', smhd, dinf, stblBox(cfg));
        var mdia = box('mdia', mdhd, hdlr, minf);
        var trak = box('trak', tkhd, mdia);

        var trex = box('trex', u32(0), u32(1), u32(1), u32(0), u32(0), u32(0x02000000));
        var mvex = box('mvex', trex);
        var moov = box('moov', mvhd, trak, mvex);
        return new Uint8Array(ftyp.concat(moov));
    }

    function buildSegment(cfg, seq, baseSamples, frames) {
        var i;
        var mfhd = box('mfhd', u32(0), u32(seq));
        var tfhd = box('tfhd', [0, 0x02, 0x00, 0x00], u32(1));

        var hi = Math.floor(baseSamples / 0x100000000);
        var lo = baseSamples >>> 0;
        var tfdt = box('tfdt', [1, 0, 0, 0], u32(hi), u32(lo));

        var samples = [];
        for (i = 0; i < frames.length; i++) samples = samples.concat(u32(SAMPLES_PER_FRAME)).concat(u32(frames[i].length));

        var trunSize = 8 + 4 + 4 + 4 + samples.length;
        var trafSize = 8 + tfhd.length + tfdt.length + trunSize;
        var moofSize = 8 + mfhd.length + trafSize;
        var dataOffset = moofSize + 8;

        var trun = box('trun', [0, 0x00, 0x03, 0x01], u32(frames.length), u32(dataOffset), samples);
        var traf = box('traf', tfhd, tfdt, trun);
        var moof = box('moof', mfhd, traf);
        var mdat = box('mdat', concat(frames));
        return new Uint8Array(moof.concat(mdat));
    }

    function create() {
        var cfg = null, init = null, seq = 0;
        var raw = new Uint8Array(1 << 20), rawLen = 0;
        var payOff = [], payLen = [];
        var parsePos = 0;

        function appendRaw(b) {
            if (rawLen + b.length > raw.length) {
                var cap = raw.length;
                while (cap < rawLen + b.length) cap *= 2;
                var n = new Uint8Array(cap); n.set(raw.subarray(0, rawLen)); raw = n;
            }
            raw.set(b, rawLen); rawLen += b.length;
        }
        function parseConfig(b, o) {
            var profile = (b[o + 2] >> 6) & 0x03;
            var freqIndex = (b[o + 2] >> 2) & 0x0f;
            var channels = ((b[o + 2] & 0x01) << 2) | ((b[o + 3] >> 6) & 0x03);
            return { aot: profile + 1, freqIndex: freqIndex, channels: channels,
                     sampleRate: RATES[freqIndex] || 44100 };
        }

        return {

            feed: function (chunk) {
                appendRaw(chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk));
                var o = parsePos;
                while (o + 7 <= rawLen) {
                    if (raw[o] !== 0xff || (raw[o + 1] & 0xf0) !== 0xf0) { o++; continue; }
                    var headerLen = (raw[o + 1] & 0x01) ? 7 : 9;
                    var frameLen = ((raw[o + 3] & 0x03) << 11) | (raw[o + 4] << 3) | ((raw[o + 5] >> 5) & 0x07);
                    if (frameLen < headerLen) { o++; continue; }
                    if (o + frameLen > rawLen) break;
                    if (!cfg) { cfg = parseConfig(raw, o); init = buildInit(cfg); }
                    payOff.push(o + headerLen); payLen.push(frameLen - headerLen);
                    o += frameLen;
                }
                parsePos = o;
            },

            segment: function (i0, i1) {
                var frames = [];
                for (var k = i0; k < i1; k++) frames.push(raw.subarray(payOff[k], payOff[k] + payLen[k]));
                return buildSegment(cfg, seq++, i0 * SAMPLES_PER_FRAME, frames);
            },
            ready: function () { return !!init; },
            init: function () { return init; },
            mime: 'audio/mp4; codecs="mp4a.40.2"',
            sampleRate: function () { return cfg ? cfg.sampleRate : 0; },
            frameCount: function () { return payOff.length; },
            duration: function () { return cfg ? payOff.length * SAMPLES_PER_FRAME / cfg.sampleRate : 0; },

            frameAt: function (t) { if (!cfg) return 0; var i = Math.floor(t * cfg.sampleRate / SAMPLES_PER_FRAME); return i < 0 ? 0 : i; },
            frameTime: function (i) { return cfg ? i * SAMPLES_PER_FRAME / cfg.sampleRate : 0; },
            config: function () { return cfg; },
        };
    }

    var api = { create: create };
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
    if (root) root.AacFmp4 = api;
})(typeof window !== 'undefined' ? window : (typeof globalThis !== 'undefined' ? globalThis : null));
