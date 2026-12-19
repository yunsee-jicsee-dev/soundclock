using System;
using System.Drawing;
using System.Globalization;
using System.Text;

public static class Dsp
    {
        public const double FMIN = 40.0;

        public static double Clamp01(double v)
        {
            if (double.IsNaN(v)) return 0.0;
            if (v < 0.0) return 0.0;
            if (v > 1.0) return 1.0;
            return v;
        }

        public static double FMax(double rate) { return Math.Min(16000.0, rate * 0.45); }

        public static double BandEdge(double rate, int i, int count)
        {
            double fmax = FMax(rate);
            return FMIN * Math.Pow(fmax / FMIN, (double)i / count);
        }

        public static double[] Hann(int n)
        {
            double[] w = new double[n];
            for (int i = 0; i < n; i++) w[i] = 0.5 - 0.5 * Math.Cos(2.0 * Math.PI * i / (n - 1));
            return w;
        }

        public static void Fft(double[] re, double[] im)
        {
            int n = re.Length;
            for (int i = 1, j = 0; i < n; i++)
            {
                int bit = n >> 1;
                for (; (j & bit) != 0; bit >>= 1) j ^= bit;
                j ^= bit;
                if (i < j)
                {
                    double t = re[i]; re[i] = re[j]; re[j] = t;
                    t = im[i]; im[i] = im[j]; im[j] = t;
                }
            }
            for (int len = 2; len <= n; len <<= 1)
            {
                double ang = -2.0 * Math.PI / len;
                double wr = Math.Cos(ang), wi = Math.Sin(ang);
                int halfLen = len >> 1;
                for (int i = 0; i < n; i += len)
                {
                    double cr = 1.0, ci = 0.0;
                    for (int k = 0; k < halfLen; k++)
                    {
                        int a = i + k, b = a + halfLen;
                        double tr = re[b] * cr - im[b] * ci;
                        double ti = re[b] * ci + im[b] * cr;
                        re[b] = re[a] - tr; im[b] = im[a] - ti;
                        re[a] += tr; im[a] += ti;
                        double ncr = cr * wr - ci * wi;
                        ci = cr * wi + ci * wr;
                        cr = ncr;
                    }
                }
            }
        }

        public static void Spectrum(double[] samples, double[] window, double[] re, double[] im, double[] mag)
        {
            int n = samples.Length;
            double wsum = 0.0;
            for (int i = 0; i < n; i++)
            {
                re[i] = samples[i] * window[i];
                im[i] = 0.0;
                wsum += window[i];
            }
            Fft(re, im);
            double scale = 2.0 / wsum;
            for (int i = 0; i < mag.Length; i++) mag[i] = Math.Sqrt(re[i] * re[i] + im[i] * im[i]) * scale;
        }

        public static void Bands(double[] mag, double rate, double gainDb, double[] levels, int count)
        {
            int half = mag.Length;
            double res = rate / (2.0 * half);
            for (int i = 0; i < count; i++)
            {
                double f0 = BandEdge(rate, i, count);
                double f1 = BandEdge(rate, i + 1, count);
                double fc = Math.Sqrt(f0 * f1);
                int b0 = (int)Math.Ceiling(f0 / res);
                int b1 = (int)Math.Ceiling(f1 / res);
                if (b1 <= b0)
                {
                    b0 = (int)Math.Round(fc / res);
                    b1 = b0 + 1;
                }
                if (b0 < 1) b0 = 1;
                if (b1 > half) b1 = half;
                if (b0 >= b1) b0 = b1 - 1;
                double peak = 0.0;
                for (int b = b0; b < b1; b++) if (mag[b] > peak) peak = mag[b];
                double db = 20.0 * Math.Log10(peak + 1e-12) + 3.0 * Math.Log(fc / 300.0, 2.0) + gainDb;
                levels[i] = Clamp01((db + 62.0) / 54.0);
            }
        }

        public static void ToMono(byte[] bytes, int frames, int channels, int bits, bool isFloat, float[] dest)
        {
            int bytesPer = bits / 8;
            int blockAlign = bytesPer * channels;
            for (int f = 0; f < frames; f++)
            {
                double sum = 0.0;
                int baseOff = f * blockAlign;
                for (int c = 0; c < channels; c++)
                {
                    int o = baseOff + c * bytesPer;
                    double s;
                    if (isFloat && bits == 32) s = BitConverter.ToSingle(bytes, o);
                    else if (isFloat && bits == 64) s = BitConverter.ToDouble(bytes, o);
                    else if (bits == 16) s = BitConverter.ToInt16(bytes, o) / 32768.0;
                    else if (bits == 24) s = ((bytes[o] << 8 | bytes[o + 1] << 16 | bytes[o + 2] << 24) >> 8) / 8388608.0;
                    else if (bits == 32) s = BitConverter.ToInt32(bytes, o) / 2147483648.0;
                    else if (bits == 8) s = (bytes[o] - 128) / 128.0;
                    else s = 0.0;
                    sum += s;
                }
                dest[f] = (float)(sum / channels);
            }
        }

        public static double Overall(double[] levels)
        {
            if (levels.Length == 0) return 0.0;
            double max = 0.0, sum = 0.0;
            foreach (double v in levels)
            {
                double c = Clamp01(v);
                if (c > max) max = c;
                sum += c;
            }
            return Clamp01(0.5 * max + 0.5 * sum / levels.Length);
        }

        // 자동 감도: 가장 높은 막대가 0.8~0.97 사이에 머물도록 천천히 조절 (볼륨을 줄여도 화면은 살아 있게)
        public static double AdjustGain(double gainDb, double maxLevel, double dt)
        {
            if (maxLevel > 0.97) gainDb -= 12.0 * dt;
            else if (maxLevel < 0.8 && maxLevel > 0.03) gainDb += 3.0 * dt;
            if (gainDb < -24.0) gainDb = -24.0;
            if (gainDb > 30.0) gainDb = 30.0;
            return gainDb;
        }

        public static Color Hsv(double h, double s, double v)
        {
            h = ((h % 360.0) + 360.0) % 360.0;
            s = Clamp01(s);
            v = Clamp01(v);
            double c = v * s;
            double x = c * (1.0 - Math.Abs((h / 60.0) % 2.0 - 1.0));
            double m = v - c;
            double r, g, b;
            if (h < 60.0) { r = c; g = x; b = 0; }
            else if (h < 120.0) { r = x; g = c; b = 0; }
            else if (h < 180.0) { r = 0; g = c; b = x; }
            else if (h < 240.0) { r = 0; g = x; b = c; }
            else if (h < 300.0) { r = x; g = 0; b = c; }
            else { r = c; g = 0; b = x; }
            return Color.FromArgb((int)Math.Round((r + m) * 255.0), (int)Math.Round((g + m) * 255.0),
                                  (int)Math.Round((b + m) * 255.0));
        }

        public static int ColorRef(Color c) { return c.R | (c.G << 8) | (c.B << 16); }

        public static double Luma(Color c) { return (0.299 * c.R + 0.587 * c.G + 0.114 * c.B) / 255.0; }

        public static string FormatTime(double ms)
        {
            if (double.IsNaN(ms) || double.IsInfinity(ms) || ms < 0) ms = 0;
            long s = (long)(ms / 1000.0);
            long h = s / 3600, m = (s / 60) % 60, sec = s % 60;
            return h > 0 ? string.Format("{0}:{1:00}:{2:00}", h, m, sec) : string.Format("{0:00}:{1:00}", m, sec);
        }

        // 전광판: 글자(한글 조합·이모지 포함) 단위로 왼쪽으로 돌림
        public static string Marquee(string text, int offset)
        {
            if (string.IsNullOrEmpty(text)) return "";
            StringInfo si = new StringInfo(text);
            int n = si.LengthInTextElements;
            int o = ((offset % n) + n) % n;
            if (o == 0) return text;
            return si.SubstringByTextElements(o) + si.SubstringByTextElements(0, o);
        }

        public static double BandCenter(double rate, int i, int count)
        {
            return Math.Sqrt(BandEdge(rate, i, count) * BandEdge(rate, i + 1, count));
        }

        public static string FreqLabel(double f)
        {
            if (f < 1000.0) return Math.Round(f).ToString("0", CultureInfo.InvariantCulture) + "Hz";
            return (f / 1000.0).ToString("0.#", CultureInfo.InvariantCulture) + "kHz";
        }

        // 글자 단위로 자르고 … 붙이기 (트레이 글자 수 제한 63자 대비)
        public static string Truncate(string text, int maxChars)
        {
            if (string.IsNullOrEmpty(text) || text.Length <= maxChars) return text ?? "";
            StringInfo si = new StringInfo(text);
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < si.LengthInTextElements; i++)
            {
                string el = si.SubstringByTextElements(i, 1);
                if (sb.Length + el.Length > maxChars - 1) break;
                sb.Append(el);
            }
            return sb.Append('…').ToString();
        }
    }
