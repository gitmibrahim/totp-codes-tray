// TotpTray.cs - TOTP Codes Tray
//
// A small Windows tray app: left-click the icon for a popup with your 2FA codes
// (live countdown, click or press Enter to copy). Right-click for Open / Dark theme /
// Start with Windows / Exit.
//
// Build:  powershell -ExecutionPolicy Bypass -File build.ps1
// (uses the C# compiler that ships with Windows - no SDK or installs needed)
//
// Written in C# 5 on purpose: that is what the built-in compiler understands.

using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("TOTP Codes Tray")]
[assembly: AssemblyProduct("TOTP Codes Tray")]
[assembly: AssemblyDescription("TOTP Codes Tray")]
[assembly: AssemblyCompany("TOTP Codes Tray")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

// ---------------------------------------------------------------- paths + settings

static class Paths
{
    public static readonly string DataDir = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "TOTP Codes Tray");
    public static readonly string StoreFile = Path.Combine(DataDir, "accounts.dat");
    public static readonly string SettingsFile = Path.Combine(DataDir, "settings.txt");
}

static class Settings
{
    public static bool Exists;
    public static bool Dark;

    public static void Load()
    {
        Exists = File.Exists(Paths.SettingsFile);
        if (!Exists) return;
        try
        {
            foreach (string line in File.ReadAllLines(Paths.SettingsFile))
            {
                int eq = line.IndexOf('=');
                if (eq <= 0) continue;
                string k = line.Substring(0, eq).Trim();
                string v = line.Substring(eq + 1).Trim();
                if (k == "theme") Dark = (v == "dark");
            }
        }
        catch (IOException) { }
    }

    public static void Save()
    {
        try
        {
            Directory.CreateDirectory(Paths.DataDir);
            File.WriteAllText(Paths.SettingsFile, "theme=" + (Dark ? "dark" : "light") + "\r\n");
            Exists = true;
        }
        catch (IOException) { }
    }
}

static class Startup
{
    const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    const string ValueName = "TOTP Codes Tray";

    public static bool IsOn()
    {
        using (RegistryKey k = Registry.CurrentUser.OpenSubKey(RunKey, false))
        {
            return k != null && k.GetValue(ValueName) != null;
        }
    }

    public static void Set(bool on)
    {
        using (RegistryKey k = Registry.CurrentUser.OpenSubKey(RunKey, true))
        {
            if (k == null) return;
            if (on) k.SetValue(ValueName, "\"" + Application.ExecutablePath + "\"");
            else k.DeleteValue(ValueName, false);
        }
    }

    // The earlier PowerShell version started itself through a Startup-folder shortcut.
    public static void RemoveLegacyShortcuts()
    {
        string dir = Environment.GetFolderPath(Environment.SpecialFolder.Startup);
        foreach (string name in new string[] { "TOTP Codes Tray.lnk", "TOTP Tray.lnk" })
        {
            try { File.Delete(Path.Combine(dir, name)); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
    }
}

// ---------------------------------------------------------------- TOTP

static class Totp
{
    const string Alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

    public static string Normalize(string key)
    {
        StringBuilder sb = new StringBuilder();
        if (key != null)
        {
            foreach (char c in key)
            {
                if (c == ' ' || c == '-' || c == '\t' || c == '\r' || c == '\n') continue;
                sb.Append(char.ToUpperInvariant(c));
            }
        }
        return sb.ToString();
    }

    public static bool IsValid(string key)
    {
        if (!Regex.IsMatch(key, "^[A-Z2-7]+=*$")) return false;
        try { return Decode(key).Length > 0; } catch (FormatException) { return false; }
    }

    public static byte[] Decode(string key)
    {
        key = key.TrimEnd('=');
        List<byte> bytes = new List<byte>();
        int buffer = 0, bits = 0;
        foreach (char c in key)
        {
            int v = Alphabet.IndexOf(c);
            if (v < 0) throw new FormatException("Invalid base32 character");
            buffer = (buffer << 5) | v;
            bits += 5;
            if (bits >= 8)
            {
                bits -= 8;
                bytes.Add((byte)((buffer >> bits) & 0xFF));
                buffer &= (1 << bits) - 1;
            }
        }
        return bytes.ToArray();
    }

    // RFC 6238 / RFC 4226: HMAC-SHA1, 30 s step, 6 digits
    public static string Code(HMACSHA1 hmac, long counter)
    {
        byte[] msg = new byte[8];
        for (int i = 7; i >= 0; i--)
        {
            msg[i] = (byte)(counter & 0xFF);
            counter >>= 8;
        }
        byte[] hash = hmac.ComputeHash(msg);
        int o = hash[19] & 0x0F;
        int n = ((hash[o] & 0x7F) << 24) | (hash[o + 1] << 16) | (hash[o + 2] << 8) | hash[o + 3];
        return (n % 1000000).ToString("D6");
    }
}

// ---------------------------------------------------------------- accounts + encrypted store

class Account
{
    public string Name;
    public string Key;
    public HMACSHA1 Hmac;                 // created once, reused for every code
    public long Counter = -1;
    public string Code = "";
    public DateTime CopiedUntil = DateTime.MinValue;
}

// Secrets are encrypted with Windows DPAPI (current user), so the file is useless on any
// other account or machine. One line per account: name <TAB> base64(encrypted key).
static class Store
{
    static readonly byte[] Entropy = Encoding.UTF8.GetBytes("TOTP Codes Tray");

    public static Account Make(string name, string key)
    {
        Account a = new Account();
        a.Name = name;
        a.Key = key;
        try { a.Hmac = new HMACSHA1(Totp.Decode(key)); } catch (FormatException) { }
        return a;
    }

    public static List<Account> Load()
    {
        List<Account> list = new List<Account>();
        if (!File.Exists(Paths.StoreFile)) return list;
        foreach (string line in File.ReadAllLines(Paths.StoreFile))
        {
            int tab = line.IndexOf('\t');
            if (tab <= 0) continue;
            try
            {
                byte[] clear = ProtectedData.Unprotect(
                    Convert.FromBase64String(line.Substring(tab + 1)), Entropy, DataProtectionScope.CurrentUser);
                list.Add(Make(line.Substring(0, tab), Encoding.UTF8.GetString(clear)));
            }
            catch (CryptographicException) { }
            catch (FormatException) { }
        }
        return list;
    }

    public static void Save(List<Account> list)
    {
        Directory.CreateDirectory(Paths.DataDir);
        List<string> lines = new List<string>();
        foreach (Account a in list)
        {
            byte[] enc = ProtectedData.Protect(Encoding.UTF8.GetBytes(a.Key), Entropy, DataProtectionScope.CurrentUser);
            lines.Add(a.Name + "\t" + Convert.ToBase64String(enc));
        }
        File.WriteAllLines(Paths.StoreFile, lines.ToArray());
    }

    public static bool Has(List<Account> list, string name)
    {
        foreach (Account a in list)
            if (string.Equals(a.Name, name, StringComparison.OrdinalIgnoreCase)) return true;
        return false;
    }

    // One-time import from the plain-text launcher files of the earlier shell/PowerShell version
    // (lines like KEY='ABCD...'). Returns how many accounts were added.
    public static int Import(List<Account> list, string dir)
    {
        int added = 0;
        if (!Directory.Exists(dir)) return 0;
        Regex rx = new Regex("^KEY='([A-Za-z2-7=]+)'", RegexOptions.Multiline);
        string[] files = Directory.GetFiles(dir);
        Array.Sort(files);
        foreach (string f in files)
        {
            try
            {
                Match m = rx.Match(File.ReadAllText(f));
                string name = Path.GetFileName(f);
                if (!m.Success || Has(list, name)) continue;
                list.Add(Make(name, Totp.Normalize(m.Groups[1].Value)));
                added++;
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        return added;
    }
}

// ---------------------------------------------------------------- look: palette, fonts, icon

class Palette
{
    public Color Border, Bg, RowAlt, Input, Name, Muted, Text, Blue, Red, Green, Sel;

    public static readonly Palette Light = new Palette
    {
        Border = Color.FromArgb(190, 196, 208), Bg = Color.FromArgb(255, 255, 255),
        RowAlt = Color.FromArgb(243, 246, 251), Input = Color.FromArgb(255, 255, 255),
        Name = Color.FromArgb(45, 50, 66), Muted = Color.FromArgb(95, 102, 120),
        Text = Color.FromArgb(15, 20, 35), Blue = Color.FromArgb(30, 100, 220),
        Red = Color.FromArgb(210, 40, 40), Green = Color.FromArgb(15, 140, 65),
        Sel = Color.FromArgb(214, 228, 255)
    };

    public static readonly Palette Dark = new Palette
    {
        Border = Color.FromArgb(72, 75, 88), Bg = Color.FromArgb(30, 31, 38),
        RowAlt = Color.FromArgb(38, 40, 49), Input = Color.FromArgb(48, 50, 60),
        Name = Color.FromArgb(232, 234, 242), Muted = Color.FromArgb(150, 157, 175),
        Text = Color.FromArgb(255, 255, 255), Blue = Color.FromArgb(90, 150, 255),
        Red = Color.FromArgb(255, 105, 105), Green = Color.FromArgb(90, 205, 130),
        Sel = Color.FromArgb(55, 70, 105)
    };
}

static class Fonts
{
    // Pixel-sized so the layout does not depend on the display scaling
    public static readonly Font Name = new Font("Segoe UI Semibold", 14f, FontStyle.Regular, GraphicsUnit.Pixel);
    public static readonly Font Code = new Font("Consolas", 28f, FontStyle.Bold, GraphicsUnit.Pixel);
    public static readonly Font Secs = new Font("Segoe UI Semibold", 15f, FontStyle.Regular, GraphicsUnit.Pixel);
    public static readonly Font Body = new Font("Segoe UI", 14f, FontStyle.Regular, GraphicsUnit.Pixel);
    public static readonly Font Small = new Font("Segoe UI Semibold", 13f, FontStyle.Regular, GraphicsUnit.Pixel);
}

static class Art
{
    // "2FA" in a square, blocky pixel font (3 x 5 cells per letter)
    static readonly string[][] Glyphs = new string[][]
    {
        new string[] { "###", "..#", "###", "#..", "###" },   // 2
        new string[] { "###", "#..", "##.", "#..", "#.." },   // F
        new string[] { "###", "#.#", "###", "#.#", "#.#" }    // A
    };

    // Draws the label as crisp filled cells, centred inside 'area'
    static void DrawLabel(Graphics g, Rectangle area, Color color)
    {
        const int cols = 11, rows = 5;     // 3 letters x 3 columns + 2 gap columns
        int cw = Math.Max(1, area.Width / cols);
        int ch = Math.Max(1, Math.Min(area.Height / rows, (int)Math.Round(cw * 1.6)));
        int x0 = area.X + (area.Width - cols * cw) / 2;
        int y0 = area.Y + (area.Height - rows * ch) / 2;
        SmoothingMode old = g.SmoothingMode;
        g.SmoothingMode = SmoothingMode.None;
        using (SolidBrush brush = new SolidBrush(color))
        {
            for (int gi = 0; gi < Glyphs.Length; gi++)
                for (int r = 0; r < rows; r++)
                    for (int c = 0; c < 3; c++)
                        if (Glyphs[gi][r][c] == '#')
                            g.FillRectangle(brush, x0 + (gi * 4 + c) * cw, y0 + r * ch, cw, ch);
        }
        g.SmoothingMode = old;
    }

    // Is the Windows taskbar light? (dark taskbar => white icon, light taskbar => black icon)
    public static bool TaskbarIsLight()
    {
        try
        {
            using (RegistryKey k = Registry.CurrentUser.OpenSubKey(
                @"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", false))
            {
                object v = (k == null) ? null : k.GetValue("SystemUsesLightTheme");
                return v is int && (int)v == 1;
            }
        }
        catch (Exception) { return false; }
    }

    // Tray icon: just the letters on a transparent background, white or near-black
    public static Icon TrayIcon(bool lightTaskbar)
    {
        int s = SystemInformation.SmallIconSize.Width;
        if (s < 16) s = 16;
        using (Bitmap bmp = new Bitmap(s, s))
        {
            using (Graphics g = Graphics.FromImage(bmp))
            {
                g.Clear(Color.Transparent);
                DrawLabel(g, new Rectangle(0, 0, s, s), lightTaskbar ? Color.FromArgb(24, 24, 24) : Color.White);
            }
            return (Icon)Icon.FromHandle(bmp.GetHicon()).Clone();
        }
    }

    static GraphicsPath RoundedRect(Rectangle rc, int radius)
    {
        int d = radius * 2;
        GraphicsPath p = new GraphicsPath();
        p.AddArc(rc.X, rc.Y, d, d, 180, 90);
        p.AddArc(rc.Right - d, rc.Y, d, d, 270, 90);
        p.AddArc(rc.Right - d, rc.Bottom - d, d, d, 0, 90);
        p.AddArc(rc.X, rc.Bottom - d, d, d, 90, 90);
        p.CloseFigure();
        return p;
    }

    // File icon (exe, installer, Task Manager list): white letters on a dark rounded badge,
    // so it reads on both light and dark backgrounds
    public static Bitmap Badge(int size)
    {
        Bitmap bmp = new Bitmap(size, size);
        using (Graphics g = Graphics.FromImage(bmp))
        {
            g.Clear(Color.Transparent);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (GraphicsPath path = RoundedRect(new Rectangle(0, 0, size - 1, size - 1), Math.Max(2, size / 5)))
            using (SolidBrush fill = new SolidBrush(Color.FromArgb(22, 26, 40)))
                g.FillPath(fill, path);
            int pad = Math.Max(1, size / 8);
            DrawLabel(g, new Rectangle(pad, pad, size - 2 * pad, size - 2 * pad), Color.White);
        }
        return bmp;
    }

    // Writes a classic multi-size .ico (32-bit frames); build.ps1 embeds it in the exe so
    // Task Manager, Explorer and the installer all show the same icon.
    public static void WriteIco(string path)
    {
        int[] sizes = new int[] { 16, 24, 32, 48, 64 };
        List<byte[]> frames = new List<byte[]>();
        foreach (int sz in sizes)
        {
            using (Bitmap bmp = Badge(sz))
            using (MemoryStream ms = new MemoryStream())
            using (BinaryWriter w = new BinaryWriter(ms))
            {
                w.Write((uint)40); w.Write(sz); w.Write(sz * 2);
                w.Write((ushort)1); w.Write((ushort)32); w.Write((uint)0);
                w.Write((uint)0); w.Write(0); w.Write(0); w.Write((uint)0); w.Write((uint)0);
                for (int y = sz - 1; y >= 0; y--)            // bottom-up rows, BGRA
                {
                    for (int x = 0; x < sz; x++)
                    {
                        Color c = bmp.GetPixel(x, y);
                        w.Write(c.B); w.Write(c.G); w.Write(c.R); w.Write(c.A);
                    }
                }
                w.Write(new byte[((sz + 31) / 32) * 4 * sz]);  // AND mask (unused with alpha)
                w.Flush();
                frames.Add(ms.ToArray());
            }
        }
        using (MemoryStream ms = new MemoryStream())
        using (BinaryWriter w = new BinaryWriter(ms))
        {
            w.Write((ushort)0); w.Write((ushort)1); w.Write((ushort)sizes.Length);
            int offset = 6 + 16 * sizes.Length;
            for (int i = 0; i < sizes.Length; i++)
            {
                w.Write((byte)sizes[i]); w.Write((byte)sizes[i]); w.Write((byte)0); w.Write((byte)0);
                w.Write((ushort)1); w.Write((ushort)32);
                w.Write((uint)frames[i].Length); w.Write((uint)offset);
                offset += frames[i].Length;
            }
            foreach (byte[] f in frames) w.Write(f);
            w.Flush();
            File.WriteAllBytes(path, ms.ToArray());
        }
    }
}

// ---------------------------------------------------------------- the code list (owner-drawn)

// One control paints every row: name, code, seconds left and the countdown bar.
class CodeList : Panel
{
    public const int RowW = 278;
    public const int RowH = 72;
    static readonly DateTime Epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
    static readonly TextFormatFlags LeftFlags = TextFormatFlags.Left | TextFormatFlags.VerticalCenter |
        TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine;

    public List<Account> Items = new List<Account>();
    public int Selected = -1;
    public Palette Pal = Palette.Light;
    public event Action<Account> RowActivated;

    public CodeList()
    {
        SetStyle(ControlStyles.Selectable | ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                 ControlStyles.OptimizedDoubleBuffer, true);
        TabStop = true;
    }

    public static double NowSeconds()
    {
        return (DateTime.UtcNow - Epoch).TotalSeconds;
    }

    public void SelectRow(int index)
    {
        if (Items.Count == 0) { Selected = -1; Invalidate(); return; }
        if (index < 0) index = 0;
        if (index >= Items.Count) index = Items.Count - 1;
        Selected = index;
        Invalidate();
    }

    public void ActivateSelected()
    {
        if (Selected >= 0 && Selected < Items.Count && RowActivated != null) RowActivated(Items[Selected]);
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        base.OnMouseDown(e);
        if (e.Button != MouseButtons.Left) return;
        int i = e.Y / RowH;
        if (i < 0 || i >= Items.Count) return;
        Focus();
        SelectRow(i);
        ActivateSelected();
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        base.OnMouseMove(e);
        Cursor = (e.Y / RowH < Items.Count) ? Cursors.Hand : Cursors.Default;
    }

    static string Group(string code)
    {
        return code.Length == 6 ? code.Substring(0, 3) + " " + code.Substring(3) : code;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.Clear(Pal.Bg);
        if (Items.Count == 0)
        {
            TextRenderer.DrawText(g, "No accounts yet.\nAdd one below.", Fonts.Body, new Rectangle(0, 0, Width, Height),
                Pal.Muted, TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
            return;
        }

        double left = 30.0 - (NowSeconds() % 30.0);
        bool urgent = left <= 5.0;
        int secs = (int)Math.Ceiling(left);
        int barW = (int)(RowW * left / 30.0);
        DateTime utc = DateTime.UtcNow;

        for (int i = 0; i < Items.Count; i++)
        {
            Account a = Items[i];
            int y = i * RowH;
            Color bg = (i == Selected) ? Pal.Sel : ((i % 2 == 0) ? Pal.Bg : Pal.RowAlt);
            using (SolidBrush b = new SolidBrush(bg)) g.FillRectangle(b, 0, y, RowW, RowH);

            TextRenderer.DrawText(g, a.Name, Fonts.Name, new Rectangle(14, y + 6, RowW - 28, 24), Pal.Name,
                LeftFlags | TextFormatFlags.EndEllipsis);
            TextRenderer.DrawText(g, a.Hmac == null ? "invalid key" : Group(a.Code), Fonts.Code,
                new Rectangle(12, y + 28, 190, 36), Pal.Text, LeftFlags);

            bool copied = utc < a.CopiedUntil;
            string status = copied ? "Copied" : secs + "s";
            Color sc = copied ? Pal.Green : (urgent ? Pal.Red : Pal.Muted);
            TextRenderer.DrawText(g, status, Fonts.Secs, new Rectangle(RowW - 92, y + 34, 80, 24), sc,
                TextFormatFlags.Right | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix);

            using (SolidBrush bar = new SolidBrush(urgent ? Pal.Red : Pal.Blue))
                g.FillRectangle(bar, 0, y + RowH - 4, barW, 4);
        }
    }
}

// ---------------------------------------------------------------- the popup window

class PopupForm : Form
{
    const int FooterH = 84;
    const int EmptyH = 70;
    const int EM_SETCUEBANNER = 0x1501;
    const int WS_EX_TOOLWINDOW = 0x80;

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, string lParam);

    readonly List<Account> accounts;
    readonly CodeList list = new CodeList();
    readonly Panel footer = new Panel();
    readonly Label status = new Label();
    readonly TextBox tbName = new TextBox();
    readonly TextBox tbKey = new TextBox();
    readonly Button btnAdd = new Button();
    readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
    Palette pal = Palette.Light;

    public int LastHideTick;

    public PopupForm(List<Account> accounts)
    {
        this.accounts = accounts;

        Text = "TOTP Codes Tray";
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        ShowIcon = false;
        TopMost = true;
        StartPosition = FormStartPosition.Manual;

        list.Items = accounts;
        list.RowActivated += CopyAccount;
        list.TabIndex = 0;
        Controls.Add(list);

        footer.TabIndex = 1;
        footer.Paint += delegate(object s, PaintEventArgs e)
        {
            using (Pen p = new Pen(pal.Border)) e.Graphics.DrawLine(p, 0, 0, footer.Width, 0);
        };
        Controls.Add(footer);

        status.AutoSize = false;
        status.Font = Fonts.Small;
        status.SetBounds(10, 10, CodeList.RowW - 20, 20);
        footer.Controls.Add(status);

        ConfigureInput(tbName, "Name", 10, 88, 0);
        ConfigureInput(tbKey, "Key", 104, 110, 1);

        btnAdd.Text = "Add";
        btnAdd.Font = Fonts.Name;
        btnAdd.FlatStyle = FlatStyle.Flat;
        btnAdd.FlatAppearance.BorderSize = 0;
        btnAdd.ForeColor = Color.White;
        btnAdd.Cursor = Cursors.Hand;
        btnAdd.TabIndex = 2;
        btnAdd.SetBounds(220, 39, 48, tbName.Height + 2);
        btnAdd.Click += delegate { AddAccount(); };
        footer.Controls.Add(btnAdd);

        timer.Interval = 250;               // only runs while the popup is open
        timer.Tick += delegate { UpdateCodes(); list.Invalidate(); };

        Deactivate += delegate { if (Visible) HidePopup(); };

        ApplyTheme();
        LayoutPopup();
    }

    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams cp = base.CreateParams;
            cp.ExStyle |= WS_EX_TOOLWINDOW;     // keep it out of Alt+Tab
            return cp;
        }
    }

    void ConfigureInput(TextBox tb, string placeholder, int x, int width, int tabIndex)
    {
        tb.Font = Fonts.Body;
        tb.SetBounds(x, 40, width, 24);
        tb.TabIndex = tabIndex;
        tb.HandleCreated += delegate { SendMessage(tb.Handle, EM_SETCUEBANNER, (IntPtr)1, placeholder); };
        footer.Controls.Add(tb);
    }

    public void ApplyTheme()
    {
        pal = Settings.Dark ? Palette.Dark : Palette.Light;
        BackColor = pal.Border;
        footer.BackColor = pal.RowAlt;
        tbName.BackColor = pal.Input; tbName.ForeColor = pal.Text;
        tbKey.BackColor = pal.Input; tbKey.ForeColor = pal.Text;
        btnAdd.BackColor = pal.Blue;
        list.Pal = pal;
        SetStatus("Add account", false, false);
        footer.Invalidate();
        list.Invalidate();
    }

    void SetStatus(string text, bool error, bool ok)
    {
        status.Text = text;
        status.ForeColor = error ? pal.Red : (ok ? pal.Green : pal.Muted);
    }

    void LayoutPopup()
    {
        int listH = accounts.Count == 0 ? EmptyH : accounts.Count * CodeList.RowH;
        list.SetBounds(1, 1, CodeList.RowW, listH);
        footer.SetBounds(1, 1 + listH, CodeList.RowW, FooterH);
        ClientSize = new Size(CodeList.RowW + 2, listH + FooterH + 2);
    }

    void UpdateCodes()
    {
        long counter = (long)Math.Floor(CodeList.NowSeconds() / 30.0);
        foreach (Account a in accounts)
        {
            if (a.Counter == counter) continue;
            a.Counter = counter;
            a.Code = a.Hmac != null ? Totp.Code(a.Hmac, counter) : "";
        }
    }

    void CopyAccount(Account a)
    {
        if (string.IsNullOrEmpty(a.Code)) return;
        try { Clipboard.SetDataObject(a.Code, true); }
        catch (ExternalException) { try { Clipboard.SetText(a.Code); } catch (ExternalException) { } }
        a.CopiedUntil = DateTime.UtcNow.AddSeconds(1.3);
        list.Invalidate();
    }

    void AddAccount()
    {
        string name = tbName.Text.Trim();
        string key = Totp.Normalize(tbKey.Text);
        if (!Regex.IsMatch(name, "^[A-Za-z0-9._-]+$")) { SetStatus("Name: letters, digits, . _ - only", true, false); return; }
        if (!Totp.IsValid(key)) { SetStatus("Key must be base32 (A-Z, 2-7)", true, false); return; }
        if (Store.Has(accounts, name)) { SetStatus("'" + name + "' already exists", true, false); return; }

        Account a = Store.Make(name, key);
        accounts.Add(a);
        try { Store.Save(accounts); }
        catch (IOException) { accounts.Remove(a); SetStatus("Could not save", true, false); return; }

        tbName.Clear();
        tbKey.Clear();
        LayoutPopup();
        Location = PopupLocation();
        UpdateCodes();
        list.SelectRow(accounts.Count - 1);
        list.Focus();
        SetStatus("Added " + name, false, true);
    }

    Point PopupLocation()
    {
        Rectangle wa = Screen.FromPoint(Cursor.Position).WorkingArea;
        return new Point(wa.Right - Width - 8, wa.Bottom - Height - 8);
    }

    public void ShowPopup()
    {
        SetStatus("Add account", false, false);
        LayoutPopup();
        Location = PopupLocation();
        UpdateCodes();
        if (list.Selected < 0) list.SelectRow(0);
        ActiveControl = list;
        timer.Start();
        Show();
        Activate();
        list.Focus();
    }

    public void HidePopup()
    {
        timer.Stop();
        Hide();
        LastHideTick = Environment.TickCount;
    }

    Control FocusedControl()
    {
        Control c = this;
        while (c is ContainerControl && ((ContainerControl)c).ActiveControl != null)
            c = ((ContainerControl)c).ActiveControl;
        return c;
    }

    // Keyboard: in the list Up/Down/Home/End move, Enter copies, Esc closes.
    // Tab goes to the Name box; in the add form Enter moves on / adds, Esc or Up returns to the list.
    protected override bool ProcessCmdKey(ref Message msg, Keys keyData)
    {
        Control active = FocusedControl();
        bool inList = (active == list);
        bool inInput = (active == tbName || active == tbKey);

        if (keyData == Keys.Escape)
        {
            if (inList) HidePopup(); else list.Focus();
            return true;
        }
        if (inList)
        {
            if (keyData == Keys.Down) { list.SelectRow(list.Selected + 1); return true; }
            if (keyData == Keys.Up) { list.SelectRow(list.Selected - 1); return true; }
            if (keyData == Keys.Home) { list.SelectRow(0); return true; }
            if (keyData == Keys.End) { list.SelectRow(accounts.Count - 1); return true; }
            if (keyData == Keys.Enter) { list.ActivateSelected(); return true; }
        }
        else if (inInput)
        {
            if (keyData == Keys.Enter)
            {
                if (active == tbName) tbKey.Focus(); else AddAccount();
                return true;
            }
            if (keyData == Keys.Up) { list.Focus(); return true; }
        }
        return base.ProcessCmdKey(ref msg, keyData);
    }
}

// ---------------------------------------------------------------- tray application

class TrayApp : ApplicationContext
{
    readonly NotifyIcon tray = new NotifyIcon();
    readonly PopupForm popup;
    bool lightTaskbar;

    public TrayApp(string importDir, System.Threading.EventWaitHandle showEvent)
    {
        Settings.Load();
        bool firstRun = !Settings.Exists;
        if (firstRun)
        {
            Startup.RemoveLegacyShortcuts();    // the earlier PowerShell version used these
            Settings.Save();
        }

        bool firstStore = !File.Exists(Paths.StoreFile);
        List<Account> accounts = Store.Load();
        int imported = 0;
        if (firstStore)
            imported += Store.Import(accounts, Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".totp"));
        if (importDir != null) imported += Store.Import(accounts, importDir);
        if (imported > 0) Store.Save(accounts);

        popup = new PopupForm(accounts);
        IntPtr warm = popup.Handle;             // create the window now so the first click is instant
        GC.KeepAlive(warm);

        lightTaskbar = Art.TaskbarIsLight();
        tray.Icon = Art.TrayIcon(lightTaskbar);
        SystemEvents.UserPreferenceChanged += OnPreferenceChanged;
        tray.Text = "TOTP Codes Tray";
        tray.ContextMenuStrip = BuildMenu();
        tray.MouseUp += OnTrayMouseUp;
        tray.Visible = true;

        // Starting the app a second time just opens the popup of the copy that is already running
        System.Threading.ThreadPool.RegisterWaitForSingleObject(showEvent,
            delegate(object state, bool timedOut)
            {
                try { popup.BeginInvoke(new MethodInvoker(popup.ShowPopup)); }
                catch (InvalidOperationException) { }
            }, null, System.Threading.Timeout.Infinite, false);

        if (imported > 0)
            tray.ShowBalloonTip(3000, "TOTP Codes Tray", "Imported " + imported + " account(s). Click the icon to see your codes.", ToolTipIcon.Info);
        else if (firstRun)
            tray.ShowBalloonTip(3000, "TOTP Codes Tray", "Running. Click the icon to see your codes.", ToolTipIcon.Info);
    }

    ContextMenuStrip BuildMenu()
    {
        ContextMenuStrip m = new ContextMenuStrip();
        m.Items.Add("Open codes", null, delegate { popup.ShowPopup(); });

        ToolStripMenuItem dark = new ToolStripMenuItem("Dark theme");
        dark.CheckOnClick = true;
        dark.Checked = Settings.Dark;
        dark.Click += delegate { Settings.Dark = dark.Checked; Settings.Save(); popup.ApplyTheme(); };
        m.Items.Add(dark);

        ToolStripMenuItem auto = new ToolStripMenuItem("Start with Windows");
        auto.CheckOnClick = true;
        auto.Checked = Startup.IsOn();
        auto.Click += delegate { Startup.Set(auto.Checked); };
        m.Items.Add(auto);

        m.Items.Add(new ToolStripSeparator());
        m.Items.Add("Exit", null, delegate
        {
            SystemEvents.UserPreferenceChanged -= OnPreferenceChanged;
            tray.Visible = false;
            tray.Dispose();
            ExitThread();
        });
        return m;
    }

    // Switch the icon between white and black when the Windows taskbar theme changes
    void OnPreferenceChanged(object sender, UserPreferenceChangedEventArgs e)
    {
        try { popup.BeginInvoke(new MethodInvoker(RefreshIcon)); }
        catch (InvalidOperationException) { }
    }

    void RefreshIcon()
    {
        bool light = Art.TaskbarIsLight();
        if (light == lightTaskbar) return;
        lightTaskbar = light;
        tray.Icon = Art.TrayIcon(light);
    }

    // Left-click toggles the popup. Ignore the click that just closed it by taking focus away.
    void OnTrayMouseUp(object sender, MouseEventArgs e)
    {
        if (e.Button != MouseButtons.Left) return;
        if (popup.Visible) popup.HidePopup();
        else if (Environment.TickCount - popup.LastHideTick > 300) popup.ShowPopup();
    }
}

static class Program
{
    [DllImport("user32.dll")]
    static extern bool AllowSetForegroundWindow(int processId);

    [STAThread]
    static void Main(string[] args)
    {
        string importDir = null;
        for (int i = 0; i < args.Length; i++)
        {
            if (args[i] == "--write-ico" && i + 1 < args.Length) { Art.WriteIco(args[i + 1]); return; }
            if (args[i] == "--autostart" && i + 1 < args.Length) { Startup.Set(args[i + 1] == "on"); return; }
            if (args[i] == "--import" && i + 1 < args.Length) importDir = args[i + 1];
        }

        const string ShowEventName = @"Local\TOTPCodesTray.Show";
        bool created;
        using (System.Threading.Mutex single = new System.Threading.Mutex(true, @"Local\TOTPCodesTray", out created))
        {
            if (!created)
            {
                // Already running: ask that copy to open its popup, then leave
                try
                {
                    AllowSetForegroundWindow(-1);
                    using (System.Threading.EventWaitHandle h = System.Threading.EventWaitHandle.OpenExisting(ShowEventName))
                        h.Set();
                }
                catch (Exception) { }
                return;
            }

            using (System.Threading.EventWaitHandle showEvent = new System.Threading.EventWaitHandle(
                false, System.Threading.EventResetMode.AutoReset, ShowEventName))
            {
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                Application.Run(new TrayApp(importDir, showEvent));
            }
        }
    }
}
