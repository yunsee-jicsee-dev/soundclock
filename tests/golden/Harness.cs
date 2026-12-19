// 원본 Dsp(DspExtract.cs)와 MainForm.Smooth로 골든 값을 만든다. 출력은 JSON.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.Text;

public static class Harness
{
    // TaskbarPlayer.cs 3259~3266행 그대로
    static void Smooth(double[] target, double[] level, double dt)
    {
        for (int i = 0; i < level.Length; i++)
        {
            if (target[i] > level[i]) level[i] += (target[i] - level[i]) * Math.Min(1.0, dt * 30.0);
            else level[i] = Math.Max(target[i], level[i] - 1.6 * dt);
        }
    }

    static string D(double v) { return v.ToString("R", CultureInfo.InvariantCulture); }

    static string Arr(double[] a)
    {
        var sb = new StringBuilder("[");
        for (int i = 0; i < a.Length; i++) { if (i > 0) sb.Append(','); sb.Append(D(a[i])); }
        return sb.Append(']').ToString();
    }

    static double[] Sine(double f, double amp, int n)
    {
        var x = new double[n];
        for (int i = 0; i < n; i++) x[i] = amp * Math.Sin(2.0 * Math.PI * f * i / 48000.0);
        return x;
    }

    static double[] Noise(int n)
    {
        var x = new double[n];
        uint s = 12345;
        for (int i = 0; i < n; i++)
        {
            s = unchecked(1664525u * s + 1013904223u);
            x[i] = (s / 4294967296.0 - 0.5) * 0.5;
        }
        return x;
    }

    static string SignalBlock(double[] sig)
    {
        int n = sig.Length;
        double[] window = Dsp.Hann(n);
        double[] re = new double[n], im = new double[n], mag = new double[n / 2];
        Dsp.Spectrum(sig, window, re, im, mag);
        double[] b32g6 = new double[32], b32gm10 = new double[32], b5g2 = new double[5];
        Dsp.Bands(mag, 48000, 6.0, b32g6, 32);
        Dsp.Bands(mag, 48000, -10.0, b32gm10, 32);
        Dsp.Bands(mag, 48000, 2.0, b5g2, 5);
        return "{\"mag\":" + Arr(mag) + ",\"bands32_g6\":" + Arr(b32g6) + ",\"bands32_gm10\":" + Arr(b32gm10)
            + ",\"bands5_g2\":" + Arr(b5g2) + "}";
    }

    public static void Main()
    {
        const int N = 4096;
        var parts = new List<string>();
        double[] chord = new double[N];
        double[] c1 = Sine(220, 0.3, N), c2 = Sine(660, 0.2, N), c3 = Sine(5000, 0.1, N);
        for (int i = 0; i < N; i++) chord[i] = c1[i] + c2[i] + c3[i];
        parts.Add("\"sine1k\":" + SignalBlock(Sine(1000, 0.5, N)));
        parts.Add("\"chord\":" + SignalBlock(chord));
        parts.Add("\"noise\":" + SignalBlock(Noise(N)));
        parts.Add("\"silence\":" + SignalBlock(new double[N]));

        parts.Add("\"hann8\":" + Arr(Dsp.Hann(8)));
        double hsum = 0; foreach (double w in Dsp.Hann(N)) hsum += w;
        parts.Add("\"hann4096_sum\":" + D(hsum));
        var edges = new double[33]; for (int i = 0; i <= 32; i++) edges[i] = Dsp.BandEdge(48000, i, 32);
        var centers = new double[32]; for (int i = 0; i < 32; i++) centers[i] = Dsp.BandCenter(48000, i, 32);
        parts.Add("\"band_edges_48k_32\":" + Arr(edges));
        parts.Add("\"band_centers_48k_32\":" + Arr(centers));

        var levels = new List<double>();
        for (int i = 0; i < 20; i++) levels.Add(0.99);
        for (int i = 0; i < 40; i++) levels.Add(0.5);
        for (int i = 0; i < 5; i++) levels.Add(0.02);
        for (int i = 0; i < 5; i++) levels.Add(0.9);
        for (int i = 0; i < 200; i++) levels.Add(1.0);
        var gains = new double[levels.Count]; double g = 6.0;
        for (int i = 0; i < levels.Count; i++) { g = Dsp.AdjustGain(g, levels[i], 0.03); gains[i] = g; }
        parts.Add("\"adjust_gain\":" + Arr(gains));

        var steps = new List<string>();
        double[] level = new double[4], target = { 0.0, 0.5, 1.0, 0.25 };
        for (int i = 0; i < 5; i++) { Smooth(target, level, 0.03); steps.Add(Arr(level)); }
        target = new double[4];
        for (int i = 0; i < 10; i++) { Smooth(target, level, 0.05); steps.Add(Arr(level)); }
        parts.Add("\"smooth\":[" + string.Join(",", steps) + "]");

        parts.Add("\"overall\":[" + D(Dsp.Overall(new double[0])) + "," + D(Dsp.Overall(new double[] { 0.2, 0.4 }))
            + "," + D(Dsp.Overall(new double[] { 1.5, -1, 0.5 })) + "]");

        double[][] hsvIn = { new double[] { 0, 1, 1 }, new double[] { 120, 1, 1 }, new double[] { 240, 0.5, 0.5 },
                             new double[] { -30, 1, 1 }, new double[] { 725, 0.3, 0.9 } };
        var hs = new List<string>();
        foreach (var h in hsvIn) { Color c = Dsp.Hsv(h[0], h[1], h[2]); hs.Add("[" + c.R + "," + c.G + "," + c.B + "]"); }
        parts.Add("\"hsv\":[" + string.Join(",", hs) + "]");

        double[] fl = { 40, 999.4, 999.6, 1000, 1550, 16000 };
        var fs = new List<string>();
        foreach (double f in fl) fs.Add("\"" + Dsp.FreqLabel(f) + "\"");
        parts.Add("\"freq_label\":[" + string.Join(",", fs) + "]");

        Console.WriteLine("{" + string.Join(",", parts) + "}");
    }
}
