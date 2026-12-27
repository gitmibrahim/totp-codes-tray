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
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Security;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("TOTP Codes Tray")]
[assembly: AssemblyProduct("TOTP Codes Tray")]
[assembly: AssemblyDescription("TOTP Codes Tray")]
[assembly: AssemblyCompany("TOTP Codes Tray")]
[assembly: AssemblyVersion("1.8.2.0")]
[assembly: AssemblyFileVersion("1.8.2.0")]

// ---------------------------------------------------------------- paths + settings

static class Paths
{
    public static readonly string DataDir = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "TOTP Codes Tray");
    public static readonly string StoreFile = Path.Combine(DataDir, "accounts.dat");
    public static readonly string UndoFile = Path.Combine(DataDir, "undo.dat");
    public static readonly string SettingsFile = Path.Combine(DataDir, "settings.txt");
}

static class Settings
{
    public const string DefaultShortcut = "Win+T";

    public static bool Exists;
    public static bool Dark;
    public static string Shortcut = DefaultShortcut;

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
                else if (k == "shortcut") Shortcut = v;
            }
        }
        catch (IOException) { }
    }

    public static void Save()
    {
        try
        {
            Directory.CreateDirectory(Paths.DataDir);
            string data = "theme=" + (Dark ? "dark" : "light") + "\r\n" +
                          "shortcut=" + (Shortcut ?? "") + "\r\n";
            File.WriteAllText(Paths.SettingsFile, data);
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
        try
        {
            using (RegistryKey k = Registry.CurrentUser.OpenSubKey(RunKey, true))
            {
                if (k == null) return;
                if (on) k.SetValue(ValueName, "\"" + Application.ExecutablePath + "\"");
                else k.DeleteValue(ValueName, false);
            }
        }
        catch (UnauthorizedAccessException) { }
        catch (SecurityException) { }
        catch (IOException) { }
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

    public static string Encode(byte[] data)
    {
        if (data == null || data.Length == 0) return "";
        StringBuilder sb = new StringBuilder((data.Length * 8 + 4) / 5);
        int buffer = 0, bits = 0;
        foreach (byte b in data)
        {
            buffer = (buffer << 8) | b;
            bits += 8;
            while (bits >= 5)
            {
                bits -= 5;
                sb.Append(Alphabet[(buffer >> bits) & 0x1F]);
                buffer &= (1 << bits) - 1;
            }
        }
        if (bits > 0)
            sb.Append(Alphabet[(buffer << (5 - bits)) & 0x1F]);
        return sb.ToString();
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
}

// Secrets (and in v2, account names too) are encrypted with Windows DPAPI (current user),
// so the file is useless on any other account or machine.
// v2 line format:  #v2 <TAB> base64(DPAPI(utf8(name + "\t" + key)))
// Legacy v1 line:  name <TAB> base64(DPAPI(utf8(key)))
static class Store
{
    static readonly byte[] Entropy = Encoding.UTF8.GetBytes("TOTP Codes Tray");
    public static readonly List<string> UnreadableLines = new List<string>();
    public static string LoadError;

    public static void EnsurePrivateDataDir()
    {
        Directory.CreateDirectory(Paths.DataDir);
        try
        {
            WindowsIdentity id = WindowsIdentity.GetCurrent();
            if (id != null && id.User != null)
            {
                DirectoryInfo di = new DirectoryInfo(Paths.DataDir);
                DirectorySecurity ds = new DirectorySecurity();
                ds.SetAccessRuleProtection(true, false);
                ds.AddAccessRule(new FileSystemAccessRule(
                    id.User,
                    FileSystemRights.FullControl,
                    InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit,
                    PropagationFlags.None,
                    AccessControlType.Allow));
                ds.AddAccessRule(new FileSystemAccessRule(
                    new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null),
                    FileSystemRights.FullControl,
                    InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit,
                    PropagationFlags.None,
                    AccessControlType.Allow));
                di.SetAccessControl(ds);
            }
        }
        catch (UnauthorizedAccessException) { }
        catch (PlatformNotSupportedException) { }
        catch (IOException) { }
        catch (SecurityException) { }
    }

    public static string SanitizeName(string s)
    {
        if (s == null) return "";
        return s.Replace('\t', ' ').Replace('\r', ' ').Replace('\n', ' ').Trim();
    }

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
        UnreadableLines.Clear();
        LoadError = null;
        if (!File.Exists(Paths.StoreFile)) return list;
        string[] lines;
        try
        {
            lines = File.ReadAllLines(Paths.StoreFile, Encoding.UTF8);
        }
        catch (IOException ex)
        {
            LoadError = ex.Message;
            return list;
        }
        catch (UnauthorizedAccessException ex)
        {
            LoadError = ex.Message;
            return list;
        }

        foreach (string line in lines)
        {
            if (string.IsNullOrEmpty(line)) continue;
            int tab = line.IndexOf('\t');
            if (tab <= 0)
            {
                UnreadableLines.Add(line);
                continue;
            }
            string prefix = line.Substring(0, tab);
            string payload = line.Substring(tab + 1);
            try
            {
                byte[] clear = ProtectedData.Unprotect(
                    Convert.FromBase64String(payload), Entropy, DataProtectionScope.CurrentUser);
                string text = Encoding.UTF8.GetString(clear);
                if (prefix == "#v2")
                {
                    int sep = text.IndexOf('\t');
                    if (sep <= 0) { UnreadableLines.Add(line); continue; }
                    list.Add(Make(SanitizeName(text.Substring(0, sep)), text.Substring(sep + 1)));
                }
                else
                {
                    list.Add(Make(SanitizeName(prefix), text));
                }
            }
            catch (CryptographicException) { UnreadableLines.Add(line); }
            catch (FormatException) { UnreadableLines.Add(line); }
        }
        return list;
    }

    public static void Save(List<Account> list)
    {
        if (LoadError != null)
            throw new IOException("Refusing to overwrite unreadable store: " + LoadError);

        EnsurePrivateDataDir();
        List<string> lines = new List<string>();
        foreach (Account a in list)
        {
            string plain = SanitizeName(a.Name) + "\t" + a.Key;
            byte[] enc = ProtectedData.Protect(Encoding.UTF8.GetBytes(plain), Entropy, DataProtectionScope.CurrentUser);
            lines.Add("#v2\t" + Convert.ToBase64String(enc));
        }
        // Preserve any unreadable entries verbatim so a transient failure never purges secrets.
        foreach (string bad in UnreadableLines)
            lines.Add(bad);

        string target = Paths.StoreFile;
        string tmp = target + ".tmp";
        string bak = target + ".bak";
        byte[] content = Encoding.UTF8.GetBytes(string.Join("\r\n", lines.ToArray()) + (lines.Count > 0 ? "\r\n" : ""));
        using (FileStream fs = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None, 4096, FileOptions.WriteThrough))
        {
            fs.Write(content, 0, content.Length);
            fs.Flush(true);
        }
        if (File.Exists(target))
            File.Replace(tmp, target, bak, true);
        else
            File.Move(tmp, target);
    }

    public static bool Has(List<Account> list, string name)
    {
        foreach (Account a in list)
            if (string.Equals(a.Name, name, StringComparison.OrdinalIgnoreCase)) return true;
        return false;
    }

    public static void SaveUndo(Account a, int index, double expiresAtUtc)
    {
        if (a == null || LoadError != null) return;
        try
        {
            EnsurePrivateDataDir();
            string plain = expiresAtUtc.ToString("R", System.Globalization.CultureInfo.InvariantCulture)
                         + "\t" + index
                         + "\t" + SanitizeName(a.Name)
                         + "\t" + a.Key;
            byte[] enc = ProtectedData.Protect(Encoding.UTF8.GetBytes(plain), Entropy, DataProtectionScope.CurrentUser);
            string tmp = Paths.UndoFile + ".tmp";
            File.WriteAllText(tmp, Convert.ToBase64String(enc), Encoding.UTF8);
            if (File.Exists(Paths.UndoFile))
                File.Replace(tmp, Paths.UndoFile, null, true);
            else
                File.Move(tmp, Paths.UndoFile);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        catch (CryptographicException) { }
    }

    public static bool LoadUndo(out Account a, out int index, out double expiresAtUtc)
    {
        a = null;
        index = -1;
        expiresAtUtc = 0.0;
        if (!File.Exists(Paths.UndoFile)) return false;
        try
        {
            string b64 = File.ReadAllText(Paths.UndoFile, Encoding.UTF8).Trim();
            byte[] clear = ProtectedData.Unprotect(Convert.FromBase64String(b64), Entropy, DataProtectionScope.CurrentUser);
            string[] parts = Encoding.UTF8.GetString(clear).Split('\t');
            if (parts.Length < 4) { ClearUndo(); return false; }
            double exp;
            int idx;
            if (!double.TryParse(parts[0], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out exp) ||
                !int.TryParse(parts[1], out idx))
            {
                ClearUndo();
                return false;
            }
            if (CodeList.NowSeconds() >= exp)
            {
                ClearUndo();
                return false;
            }
            string name = SanitizeName(parts[2]);
            string key = Totp.Normalize(parts[3]);
            if (string.IsNullOrEmpty(name) || !Totp.IsValid(key))
            {
                ClearUndo();
                return false;
            }
            a = Make(name, key);
            index = idx;
            expiresAtUtc = exp;
            return true;
        }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
        catch (CryptographicException) { ClearUndo(); return false; }
        catch (FormatException) { ClearUndo(); return false; }
    }

    public static void ClearUndo()
    {
        try { if (File.Exists(Paths.UndoFile)) File.Delete(Paths.UndoFile); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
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
                string name = SanitizeName(Path.GetFileName(f));
                if (!m.Success || string.IsNullOrEmpty(name) || Has(list, name)) continue;
                list.Add(Make(name, Totp.Normalize(m.Groups[1].Value)));
                added++;
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        return added;
    }
}

// ---------------------------------------------------------------- Google Authenticator / otpauth bulk import

class ImportBatch
{
    public readonly List<Account> Ready = new List<Account>();
    public int Duplicates;
    public int Unsupported;
    public int InvalidUrls;
    public int UrlsFound;
}

static class OtpImport
{
    public static ImportBatch ParseText(string text, List<Account> existing)
    {
        ImportBatch batch = new ImportBatch();
        if (string.IsNullOrWhiteSpace(text)) return batch;

        MatchCollection matches = Regex.Matches(text, @"otpauth(?:-migration)?://[^\s""'<>]+", RegexOptions.IgnoreCase);
        batch.UrlsFound = matches.Count;
        if (matches.Count == 0) return batch;

        List<Account> seen = new List<Account>(existing);
        foreach (Match m in matches)
        {
            string url = m.Value.Trim().TrimEnd(',', ';', ')', ']');
            if (url.StartsWith("otpauth-migration://", StringComparison.OrdinalIgnoreCase))
            {
                try { ParseMigrationUrl(url, seen, batch); }
                catch (FormatException) { batch.InvalidUrls++; }
            }
            else if (url.StartsWith("otpauth://", StringComparison.OrdinalIgnoreCase))
            {
                try { ParseOtpAuthUrl(url, seen, batch); }
                catch (FormatException) { batch.InvalidUrls++; }
            }
        }
        return batch;
    }

    static void AddCandidate(string rawName, string issuer, string base32Key, List<Account> seen, ImportBatch batch)
    {
        string key = Totp.Normalize(base32Key);
        if (!Totp.IsValid(key)) { batch.InvalidUrls++; return; }

        string name = FormatAccountName(rawName, issuer);
        foreach (Account a in seen)
        {
            if (string.Equals(a.Key, key, StringComparison.OrdinalIgnoreCase) &&
                string.Equals(a.Name, name, StringComparison.OrdinalIgnoreCase))
            {
                batch.Duplicates++;
                return;
            }
        }

        string unique = name;
        int suffix = 2;
        while (Store.Has(seen, unique))
        {
            unique = name + " (" + suffix + ")";
            suffix++;
        }

        Account acc = Store.Make(unique, key);
        seen.Add(acc);
        batch.Ready.Add(acc);
    }

    static string FormatAccountName(string rawName, string issuer)
    {
        string n = SanitizeName(rawName);
        string iss = SanitizeName(issuer);
        if (iss.Length > 0 && n.Length > 0)
        {
            if (n.StartsWith(iss + ":", StringComparison.OrdinalIgnoreCase) ||
                string.Equals(n, iss, StringComparison.OrdinalIgnoreCase))
                return n;
            return iss + ": " + n;
        }
        if (n.Length > 0) return n;
        if (iss.Length > 0) return iss;
        return "Account";
    }

    static string SanitizeName(string s)
    {
        return Store.SanitizeName(s);
    }

    static Dictionary<string, string> ParseQuery(string query)
    {
        Dictionary<string, string> map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        if (string.IsNullOrEmpty(query)) return map;
        string q = query[0] == '?' ? query.Substring(1) : query;
        foreach (string part in q.Split('&'))
        {
            if (part.Length == 0) continue;
            int eq = part.IndexOf('=');
            string k = Uri.UnescapeDataString((eq >= 0 ? part.Substring(0, eq) : part).Replace('+', ' '));
            string v = eq >= 0 ? Uri.UnescapeDataString(part.Substring(eq + 1)) : "";
            map[k] = v;
        }
        return map;
    }

    static void ParseOtpAuthUrl(string url, List<Account> seen, ImportBatch batch)
    {
        Uri uri = new Uri(url);
        if (!string.Equals(uri.Host, "totp", StringComparison.OrdinalIgnoreCase))
        {
            batch.Unsupported++;
            return;
        }

        Dictionary<string, string> q = ParseQuery(uri.Query);
        string secret;
        if (!q.TryGetValue("secret", out secret) || string.IsNullOrEmpty(secret))
        {
            batch.InvalidUrls++;
            return;
        }

        string alg;
        if (q.TryGetValue("algorithm", out alg) && alg.Length > 0 &&
            !string.Equals(alg, "SHA1", StringComparison.OrdinalIgnoreCase))
        {
            batch.Unsupported++;
            return;
        }

        string digits;
        if (q.TryGetValue("digits", out digits) && digits.Length > 0 && digits != "6")
        {
            batch.Unsupported++;
            return;
        }

        string period;
        if (q.TryGetValue("period", out period) && period.Length > 0 && period != "30")
        {
            batch.Unsupported++;
            return;
        }

        string label = Uri.UnescapeDataString(uri.AbsolutePath.TrimStart('/'));
        string issuer;
        q.TryGetValue("issuer", out issuer);
        AddCandidate(label, issuer, secret, seen, batch);
    }

    static void ParseMigrationUrl(string url, List<Account> seen, ImportBatch batch)
    {
        Uri uri = new Uri(url);
        Dictionary<string, string> q = ParseQuery(uri.Query);
        string data;
        if (!q.TryGetValue("data", out data) || string.IsNullOrEmpty(data))
            throw new FormatException("Missing data parameter");

        // Tolerate URL-safe base64 and '+' turned into space by form-style unescaping
        string b64 = data.Trim().Replace(' ', '+').Replace('-', '+').Replace('_', '/');
        int rem = b64.Length % 4;
        if (rem != 0) b64 = b64 + new string('=', 4 - rem);

        byte[] payload = Convert.FromBase64String(b64);
        ParseMigrationPayload(payload, seen, batch);
    }

    // Protobuf wire decoder for Google Authenticator MigrationPayload
    static void ParseMigrationPayload(byte[] buf, List<Account> seen, ImportBatch batch)
    {
        int pos = 0;
        while (pos < buf.Length)
        {
            ulong tag = ReadVarint(buf, ref pos);
            int field = (int)(tag >> 3);
            int wire = (int)(tag & 7);
            if (field == 1 && wire == 2)
            {
                ulong len64 = ReadVarint(buf, ref pos);
                if (len64 > (ulong)(buf.Length - pos)) throw new FormatException("Truncated otp_parameters");
                int len = (int)len64;
                ParseOtpParameters(buf, pos, pos + len, seen, batch);
                pos += len;
            }
            else
            {
                SkipField(buf, ref pos, wire);
            }
        }
    }

    static void ParseOtpParameters(byte[] buf, int start, int end, List<Account> seen, ImportBatch batch)
    {
        byte[] secret = null;
        string name = "";
        string issuer = "";
        int algorithm = 0;  // 0 = unspecified, 1 = SHA1
        int digits = 0;     // 0 = unspecified, 1 = 6 digits
        int type = 0;       // 0 = unspecified, 1 = HOTP, 2 = TOTP

        int pos = start;
        while (pos < end)
        {
            ulong tag = ReadVarint(buf, ref pos);
            int field = (int)(tag >> 3);
            int wire = (int)(tag & 7);
            if (field == 1 && wire == 2) secret = ReadBytes(buf, ref pos, end);
            else if (field == 2 && wire == 2) name = Encoding.UTF8.GetString(ReadBytes(buf, ref pos, end));
            else if (field == 3 && wire == 2) issuer = Encoding.UTF8.GetString(ReadBytes(buf, ref pos, end));
            else if (field == 4 && wire == 0) algorithm = (int)ReadVarint(buf, ref pos);
            else if (field == 5 && wire == 0) digits = (int)ReadVarint(buf, ref pos);
            else if (field == 6 && wire == 0) type = (int)ReadVarint(buf, ref pos);
            else SkipField(buf, ref pos, wire, end);
        }

        if ((type != 0 && type != 2) || (algorithm != 0 && algorithm != 1) || (digits != 0 && digits != 1))
        {
            batch.Unsupported++;
            return;
        }
        if (secret == null || secret.Length == 0)
        {
            batch.InvalidUrls++;
            return;
        }

        AddCandidate(name, issuer, Totp.Encode(secret), seen, batch);
    }

    static ulong ReadVarint(byte[] buf, ref int pos)
    {
        ulong result = 0;
        int shift = 0;
        while (pos < buf.Length)
        {
            byte b = buf[pos++];
            result |= (ulong)(b & 0x7F) << shift;
            if ((b & 0x80) == 0) return result;
            shift += 7;
            if (shift >= 64) throw new FormatException("Varint overflow");
        }
        throw new FormatException("Unexpected end of protobuf");
    }

    static byte[] ReadBytes(byte[] buf, ref int pos, int limit)
    {
        ulong len64 = ReadVarint(buf, ref pos);
        if (len64 > (ulong)(limit - pos)) throw new FormatException("Truncated bytes");
        int len = (int)len64;
        byte[] outBytes = new byte[len];
        Buffer.BlockCopy(buf, pos, outBytes, 0, len);
        pos += len;
        return outBytes;
    }

    static void SkipField(byte[] buf, ref int pos, int wire)
    {
        SkipField(buf, ref pos, wire, buf.Length);
    }

    static void SkipField(byte[] buf, ref int pos, int wire, int limit)
    {
        if (wire == 0) ReadVarint(buf, ref pos);
        else if (wire == 1) { if (limit - pos < 8) throw new FormatException(); pos += 8; }
        else if (wire == 2) { ulong len64 = ReadVarint(buf, ref pos); if (len64 > (ulong)(limit - pos)) throw new FormatException(); pos += (int)len64; }
        else if (wire == 5) { if (limit - pos < 4) throw new FormatException(); pos += 4; }
        else throw new FormatException("Unsupported protobuf wire type");
    }
}

// ---------------------------------------------------------------- export (otpauth:// and otpauth-migration://)

static class OtpExport
{
    static void SplitIssuerAndName(string fullName, out string issuer, out string name)
    {
        issuer = "";
        name = fullName ?? "Account";
        int idx = name.IndexOf(':');
        if (idx > 0 && idx < name.Length - 1)
        {
            issuer = name.Substring(0, idx).Trim();
            name = name.Substring(idx + 1).Trim();
        }
    }

    public static int CountExportable(List<Account> accounts)
    {
        int n = 0;
        foreach (Account a in accounts)
            if (a != null && !string.IsNullOrEmpty(a.Key) && Totp.IsValid(a.Key)) n++;
        return n;
    }

    public static string ToOtpAuthUrls(List<Account> accounts)
    {
        StringBuilder sb = new StringBuilder();
        foreach (Account a in accounts)
        {
            if (a == null || string.IsNullOrEmpty(a.Key) || !Totp.IsValid(a.Key)) continue;
            string issuer, label;
            SplitIssuerAndName(a.Name, out issuer, out label);
            string pathLabel = issuer.Length > 0 ? (issuer + ":" + label) : label;
            string url = "otpauth://totp/" + Uri.EscapeDataString(pathLabel)
                       + "?secret=" + Uri.EscapeDataString(Totp.Normalize(a.Key));
            if (issuer.Length > 0)
                url += "&issuer=" + Uri.EscapeDataString(issuer);
            url += "&algorithm=SHA1&digits=6&period=30";
            if (sb.Length > 0) sb.Append("\r\n");
            sb.Append(url);
        }
        return sb.ToString();
    }

    public static string ToMigrationUrl(List<Account> accounts)
    {
        List<byte> payload = new List<byte>();
        int count = 0;
        foreach (Account a in accounts)
        {
            if (a == null || string.IsNullOrEmpty(a.Key) || !Totp.IsValid(a.Key)) continue;
            byte[] secret;
            try { secret = Totp.Decode(a.Key); }
            catch (FormatException) { continue; }
            if (secret.Length == 0) continue;

            string issuer, name;
            SplitIssuerAndName(a.Name, out issuer, out name);

            List<byte> entry = new List<byte>();
            WriteBytesField(entry, 1, secret);
            if (name.Length > 0) WriteStringField(entry, 2, name);
            if (issuer.Length > 0) WriteStringField(entry, 3, issuer);
            WriteVarintField(entry, 4, 1); // algorithm: SHA1
            WriteVarintField(entry, 5, 1); // digits: 6
            WriteVarintField(entry, 6, 2); // type: TOTP

            WriteBytesField(payload, 1, entry.ToArray());
            count++;
        }
        if (count == 0) return "";

        WriteVarintField(payload, 2, 1); // version
        WriteVarintField(payload, 3, 1); // batch_size
        WriteVarintField(payload, 4, 0); // batch_index
        int batchId = new Random().Next(1, int.MaxValue);
        WriteVarintField(payload, 5, (ulong)(uint)batchId);

        string b64 = Convert.ToBase64String(payload.ToArray());
        return "otpauth-migration://offline?data=" + Uri.EscapeDataString(b64);
    }

    static void WriteVarint(List<byte> dst, ulong val)
    {
        while (val >= 0x80)
        {
            dst.Add((byte)((val & 0x7F) | 0x80));
            val >>= 7;
        }
        dst.Add((byte)val);
    }

    static void WriteVarintField(List<byte> dst, int field, ulong val)
    {
        WriteVarint(dst, (ulong)((field << 3) | 0));
        WriteVarint(dst, val);
    }

    static void WriteBytesField(List<byte> dst, int field, byte[] data)
    {
        WriteVarint(dst, (ulong)((field << 3) | 2));
        WriteVarint(dst, (ulong)data.Length);
        dst.AddRange(data);
    }

    static void WriteStringField(List<byte> dst, int field, string value)
    {
        WriteBytesField(dst, field, Encoding.UTF8.GetBytes(value));
    }
}

// ---------------------------------------------------------------- pure-C# QR code decoder (ISO/IEC 18004)

static class QrDecoder
{
    static readonly byte[,] EcCodewordsPerBlock = new byte[4, 41]
    {
        { 0,  7, 10, 15, 20, 26, 18, 20, 24, 30, 18, 20, 24, 26, 30, 22, 24, 28, 30, 28, 28, 28, 28, 30, 30, 26, 28, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30 }, // L
        { 0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26, 26, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28 }, // M
        { 0, 13, 22, 18, 26, 18, 24, 18, 22, 20, 24, 28, 26, 24, 20, 30, 24, 28, 28, 26, 30, 28, 30, 30, 30, 30, 28, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30 }, // Q
        { 0, 17, 28, 22, 16, 22, 28, 26, 26, 24, 28, 24, 28, 22, 24, 24, 30, 28, 28, 26, 28, 30, 24, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30 }  // H
    };

    static readonly byte[,] NumEcBlocks = new byte[4, 41]
    {
        { 0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4,  4,  4,  4,  4,  6,  6,  6,  6,  7,  8,  8,  9,  9, 10, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 19, 20, 21, 22, 24, 25 }, // L
        { 0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5,  5,  8,  9,  9, 10, 10, 11, 13, 14, 16, 17, 17, 18, 20, 21, 23, 25, 26, 28, 29, 31, 33, 35, 37, 38, 40, 43, 45, 47, 49 }, // M
        { 0, 1, 1, 2, 2, 4, 4, 6, 6, 8, 8,  8, 10, 12, 16, 12, 17, 16, 18, 21, 20, 23, 23, 25, 27, 29, 34, 34, 35, 38, 40, 43, 45, 48, 51, 53, 56, 59, 62, 65, 68 }, // Q
        { 0, 1, 1, 2, 4, 4, 4, 5, 6, 8, 8, 11, 11, 16, 16, 18, 16, 19, 21, 25, 25, 25, 34, 30, 32, 35, 37, 40, 42, 45, 48, 51, 54, 57, 60, 63, 66, 70, 74, 77, 81 }  // H
    };

    static readonly int[] GfExp = new int[512];
    static readonly int[] GfLog = new int[256];
    static readonly int[] FormatTable = new int[32];
    static readonly int[] VersionTable = new int[34]; // versions 7..40
    static readonly string AlphanumericChars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:";

    static QrDecoder()
    {
        int x = 1;
        for (int i = 0; i < 255; i++)
        {
            GfExp[i] = x;
            GfLog[x] = i;
            x <<= 1;
            if ((x & 0x100) != 0) x ^= 0x11D;
        }
        for (int i = 255; i < 512; i++) GfExp[i] = GfExp[i - 255];

        for (int i = 0; i < 32; i++)
        {
            int d = i << 10;
            int rem = d;
            for (int bit = 14; bit >= 10; bit--)
                if (((rem >> bit) & 1) != 0) rem ^= 0x537 << (bit - 10);
            FormatTable[i] = (d | rem) ^ 0x5412;
        }

        for (int v = 7; v <= 40; v++)
        {
            int d = v << 12;
            int rem = d;
            for (int bit = 17; bit >= 12; bit--)
                if (((rem >> bit) & 1) != 0) rem ^= 0x1F25 << (bit - 12);
            VersionTable[v - 7] = d | rem;
        }
    }

    static int GfMul(int a, int b) { return (a == 0 || b == 0) ? 0 : GfExp[GfLog[a] + GfLog[b]]; }
    static int GfDiv(int a, int b) { return a == 0 ? 0 : GfExp[GfLog[a] + 255 - GfLog[b]]; }

    public static string Decode(Bitmap source)
    {
        if (source == null || source.Width < 21 || source.Height < 21) return null;

        // Try original resolution first (clamped if huge), then downscaled if image is large
        string res = DecodeBitmapScaled(source, source.Width, source.Height);
        if (res != null) return res;

        int maxDim = Math.Max(source.Width, source.Height);
        if (maxDim > 1000)
        {
            double s = 900.0 / maxDim;
            int nw = Math.Max(21, (int)Math.Round(source.Width * s));
            int nh = Math.Max(21, (int)Math.Round(source.Height * s));
            res = DecodeBitmapScaled(source, nw, nh);
            if (res != null) return res;
        }
        return null;
    }

    static string DecodeBitmapScaled(Bitmap source, int w, int h)
    {
        byte[] gray = ToGrayscale(source, w, h);

        // 1. Global Otsu threshold
        int otsu = ComputeOtsu(gray);
        bool[] bits = ThresholdGlobal(gray, otsu, false);
        string res = TryDecodeBinary(bits, w, h);
        if (res != null) return res;

        // 2. Adaptive local mean (great for uneven lighting / phone photos)
        int block = Math.Max(15, Math.Min(w, h) / 14);
        if ((block & 1) == 0) block++;
        bits = ThresholdAdaptive(gray, w, h, block, 8, false);
        res = TryDecodeBinary(bits, w, h);
        if (res != null) return res;

        // 3. Tighter glare-resistant adaptive passes (cuts across bright phone-screen reflections)
        int smallBlock = Math.Max(11, Math.Min(w, h) / 24);
        if ((smallBlock & 1) == 0) smallBlock++;
        bits = ThresholdAdaptive(gray, w, h, smallBlock, 3, false);
        res = TryDecodeBinary(bits, w, h);
        if (res != null) return res;

        bits = ThresholdAdaptive(gray, w, h, block, 14, false);
        res = TryDecodeBinary(bits, w, h);
        if (res != null) return res;

        bits = ThresholdAdaptive(gray, w, h, smallBlock, 10, false);
        res = TryDecodeBinary(bits, w, h);
        if (res != null) return res;

        // 4. Inverted Otsu (for light-on-dark QR codes)
        bits = ThresholdGlobal(gray, otsu, true);
        res = TryDecodeBinary(bits, w, h);
        if (res != null) return res;

        // 5. Inverted adaptive
        bits = ThresholdAdaptive(gray, w, h, block, 8, true);
        res = TryDecodeBinary(bits, w, h);
        if (res != null) return res;

        // 6. Very low contrast adaptive (faint modules washed out by glare)
        bits = ThresholdAdaptive(gray, w, h, Math.Max(9, smallBlock), 1, false);
        res = TryDecodeBinary(bits, w, h);
        if (res != null) return res;

        // 7. Highlight-compressed gamma + adaptive (darkens washed-out phone reflections)
        byte[] comp = new byte[gray.Length];
        for (int i = 0; i < gray.Length; i++)
            comp[i] = (byte)Math.Min(255, Math.Pow(gray[i] / 255.0, 2.2) * 255.0);
        bits = ThresholdAdaptive(comp, w, h, smallBlock, 3, false);
        return TryDecodeBinary(bits, w, h);
    }

    static byte[] ToGrayscale(Bitmap src, int w, int h)
    {
        byte[] gray = new byte[w * h];
        using (Bitmap bmp = new Bitmap(w, h, PixelFormat.Format32bppArgb))
        {
            using (Graphics g = Graphics.FromImage(bmp))
            {
                g.Clear(Color.White);
                g.InterpolationMode = InterpolationMode.HighQualityBilinear;
                g.DrawImage(src, new Rectangle(0, 0, w, h));
            }
            BitmapData bd = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
            try
            {
                int stride = bd.Stride;
                byte[] buf = new byte[Math.Abs(stride) * h];
                Marshal.Copy(bd.Scan0, buf, 0, buf.Length);
                for (int y = 0; y < h; y++)
                {
                    int rowOff = y * stride;
                    int dstOff = y * w;
                    for (int x = 0; x < w; x++)
                    {
                        int p = rowOff + x * 4;
                        int b = buf[p], gr = buf[p + 1], r = buf[p + 2];
                        gray[dstOff + x] = (byte)((r * 77 + gr * 150 + b * 29) >> 8);
                    }
                }
            }
            finally { bmp.UnlockBits(bd); }
        }
        return gray;
    }

    static int ComputeOtsu(byte[] gray)
    {
        int[] hist = new int[256];
        for (int i = 0; i < gray.Length; i++) hist[gray[i]]++;
        int total = gray.Length;
        double sum = 0;
        for (int t = 0; t < 256; t++) sum += t * (double)hist[t];
        double sumB = 0;
        int wB = 0;
        double varMax = -1;
        int threshold = 128;
        for (int t = 0; t < 256; t++)
        {
            wB += hist[t];
            if (wB == 0) continue;
            int wF = total - wB;
            if (wF == 0) break;
            sumB += t * (double)hist[t];
            double mB = sumB / wB;
            double mF = (sum - sumB) / wF;
            double varBetween = (double)wB * wF * (mB - mF) * (mB - mF);
            if (varBetween > varMax) { varMax = varBetween; threshold = t; }
        }
        return threshold;
    }

    static bool[] ThresholdGlobal(byte[] gray, int thr, bool invert)
    {
        bool[] bits = new bool[gray.Length];
        for (int i = 0; i < gray.Length; i++)
        {
            bool dark = gray[i] <= thr;
            bits[i] = invert ? !dark : dark;
        }
        return bits;
    }

    static bool[] ThresholdAdaptive(byte[] gray, int w, int h, int block, int bias, bool invert)
    {
        int r = block / 2;
        long[] integral = new long[(w + 1) * (h + 1)];
        for (int y = 0; y < h; y++)
        {
            long rowSum = 0;
            int prev = y * (w + 1);
            int cur = (y + 1) * (w + 1);
            int go = y * w;
            for (int x = 0; x < w; x++)
            {
                rowSum += gray[go + x];
                integral[cur + x + 1] = integral[prev + x + 1] + rowSum;
            }
        }
        bool[] bits = new bool[w * h];
        for (int y = 0; y < h; y++)
        {
            int y0 = Math.Max(0, y - r);
            int y1 = Math.Min(h - 1, y + r);
            for (int x = 0; x < w; x++)
            {
                int x0 = Math.Max(0, x - r);
                int x1 = Math.Min(w - 1, x + r);
                int area = (x1 - x0 + 1) * (y1 - y0 + 1);
                long sum = integral[(y1 + 1) * (w + 1) + (x1 + 1)]
                         - integral[y0 * (w + 1) + (x1 + 1)]
                         - integral[(y1 + 1) * (w + 1) + x0]
                         + integral[y0 * (w + 1) + x0];
                int mean = (int)(sum / area);
                bool dark = gray[y * w + x] < (mean - bias);
                bits[y * w + x] = invert ? !dark : dark;
            }
        }
        return bits;
    }

    struct Finder
    {
        public float X, Y, Size;
        public int Count;
    }

    static bool IsFinderRatio(int[] c)
    {
        int total = 0;
        for (int i = 0; i < 5; i++)
        {
            if (c[i] == 0) return false;
            total += c[i];
        }
        if (total < 7) return false;
        float mod = total / 7.0f;
        float maxVar = mod * 0.65f;
        return Math.Abs(mod - c[0]) < maxVar &&
               Math.Abs(mod - c[1]) < maxVar &&
               Math.Abs(3.0f * mod - c[2]) < 3.0f * maxVar &&
               Math.Abs(mod - c[3]) < maxVar &&
               Math.Abs(mod - c[4]) < maxVar;
    }

    static float CenterFromEnd(int[] c, int end)
    {
        return (end - c[4] - c[3]) - c[2] / 2.0f;
    }

    static bool GetBit(bool[] bits, int w, int h, int x, int y)
    {
        if (x < 0 || y < 0 || x >= w || y >= h) return false;
        return bits[y * w + x];
    }

    static float CrossCheckVertical(bool[] bits, int w, int h, int startY, int cx, int maxCount, int origTotal)
    {
        int[] c = new int[5];
        int y = startY;
        while (y >= 0 && GetBit(bits, w, h, cx, y)) { c[2]++; y--; }
        if (y < 0) return -1;
        while (y >= 0 && !GetBit(bits, w, h, cx, y) && c[1] <= maxCount) { c[1]++; y--; }
        if (y < 0 || c[1] > maxCount) return -1;
        while (y >= 0 && GetBit(bits, w, h, cx, y) && c[0] <= maxCount) { c[0]++; y--; }
        if (c[0] > maxCount) return -1;

        y = startY + 1;
        while (y < h && GetBit(bits, w, h, cx, y)) { c[2]++; y++; }
        if (y >= h) return -1;
        while (y < h && !GetBit(bits, w, h, cx, y) && c[3] < maxCount) { c[3]++; y++; }
        if (y >= h || c[3] >= maxCount) return -1;
        while (y < h && GetBit(bits, w, h, cx, y) && c[4] < maxCount) { c[4]++; y++; }
        if (c[4] >= maxCount) return -1;

        int total = c[0] + c[1] + c[2] + c[3] + c[4];
        if (5 * Math.Abs(total - origTotal) >= 2 * origTotal) return -1;
        return IsFinderRatio(c) ? CenterFromEnd(c, y) : -1;
    }

    static float CrossCheckHorizontal(bool[] bits, int w, int h, int startX, int cy, int maxCount, int origTotal)
    {
        int[] c = new int[5];
        int x = startX;
        while (x >= 0 && GetBit(bits, w, h, x, cy)) { c[2]++; x--; }
        if (x < 0) return -1;
        while (x >= 0 && !GetBit(bits, w, h, x, cy) && c[1] <= maxCount) { c[1]++; x--; }
        if (x < 0 || c[1] > maxCount) return -1;
        while (x >= 0 && GetBit(bits, w, h, x, cy) && c[0] <= maxCount) { c[0]++; x--; }
        if (c[0] > maxCount) return -1;

        x = startX + 1;
        while (x < w && GetBit(bits, w, h, x, cy)) { c[2]++; x++; }
        if (x >= w) return -1;
        while (x < w && !GetBit(bits, w, h, x, cy) && c[3] < maxCount) { c[3]++; x++; }
        if (x >= w || c[3] >= maxCount) return -1;
        while (x < w && GetBit(bits, w, h, x, cy) && c[4] < maxCount) { c[4]++; x++; }
        if (c[4] >= maxCount) return -1;

        int total = c[0] + c[1] + c[2] + c[3] + c[4];
        if (5 * Math.Abs(total - origTotal) >= 2 * origTotal) return -1;
        return IsFinderRatio(c) ? CenterFromEnd(c, x) : -1;
    }

    static bool CrossCheckDiagonal(bool[] bits, int w, int h, int cx, int cy)
    {
        int[] c = new int[5];
        int i = 0;
        while (cy - i >= 0 && cx - i >= 0 && GetBit(bits, w, h, cx - i, cy - i)) { c[2]++; i++; }
        if (c[2] == 0) return false;
        while (cy - i >= 0 && cx - i >= 0 && !GetBit(bits, w, h, cx - i, cy - i)) { c[1]++; i++; }
        if (c[1] == 0) return false;
        while (cy - i >= 0 && cx - i >= 0 && GetBit(bits, w, h, cx - i, cy - i)) { c[0]++; i++; }
        if (c[0] == 0) return false;

        i = 1;
        while (cy + i < h && cx + i < w && GetBit(bits, w, h, cx + i, cy + i)) { c[2]++; i++; }
        while (cy + i < h && cx + i < w && !GetBit(bits, w, h, cx + i, cy + i)) { c[3]++; i++; }
        if (c[3] == 0) return false;
        while (cy + i < h && cx + i < w && GetBit(bits, w, h, cx + i, cy + i)) { c[4]++; i++; }
        if (c[4] == 0) return false;

        return IsFinderRatio(c);
    }

    static List<Finder> FindPatterns(bool[] bits, int w, int h)
    {
        List<Finder> found = new List<Finder>();
        int skip = Math.Max(1, Math.Min(w, h) / 200);
        int[] c = new int[5];

        for (int y = 0; y < h; y += skip)
        {
            Array.Clear(c, 0, 5);
            int state = 0;
            for (int x = 0; x < w; x++)
            {
                if (bits[y * w + x])
                {
                    if ((state & 1) == 1) state++;
                    c[state]++;
                }
                else
                {
                    if ((state & 1) == 0)
                    {
                        if (state == 4)
                        {
                            if (IsFinderRatio(c))
                            {
                                TryAddFinder(found, bits, w, h, c, x, y);
                                Array.Clear(c, 0, 5);
                                state = 0;
                            }
                            else
                            {
                                c[0] = c[2]; c[1] = c[3]; c[2] = c[4]; c[3] = 1; c[4] = 0;
                                state = 3;
                            }
                        }
                        else { state++; c[state]++; }
                    }
                    else c[state]++;
                }
            }
            if (state == 4 && IsFinderRatio(c))
                TryAddFinder(found, bits, w, h, c, w, y);
        }

        // Keep strongest candidates first
        found.Sort(delegate(Finder a, Finder b) { return b.Count.CompareTo(a.Count); });
        return found;
    }

    static void TryAddFinder(List<Finder> found, bool[] bits, int w, int h, int[] c, int endX, int y)
    {
        int total = c[0] + c[1] + c[2] + c[3] + c[4];
        float cx = CenterFromEnd(c, endX);
        float cy = CrossCheckVertical(bits, w, h, y, (int)cx, c[2], total);
        if (cy < 0) return;
        cx = CrossCheckHorizontal(bits, w, h, (int)cx, (int)cy, c[2], total);
        if (cx < 0) return;
        if (!CrossCheckDiagonal(bits, w, h, (int)cx, (int)cy)) return;

        float modSize = total / 7.0f;
        for (int i = 0; i < found.Count; i++)
        {
            Finder f = found[i];
            if (Math.Abs(f.X - cx) < modSize * 2.5f && Math.Abs(f.Y - cy) < modSize * 2.5f &&
                Math.Abs(f.Size - modSize) <= Math.Max(1.0f, f.Size * 0.6f))
            {
                int n = f.Count + 1;
                f.X = (f.X * f.Count + cx) / n;
                f.Y = (f.Y * f.Count + cy) / n;
                f.Size = (f.Size * f.Count + modSize) / n;
                f.Count = n;
                found[i] = f;
                return;
            }
        }
        Finder nf = new Finder();
        nf.X = cx; nf.Y = cy; nf.Size = modSize; nf.Count = 1;
        found.Add(nf);
    }

    static float Dist(Finder a, Finder b)
    {
        float dx = a.X - b.X, dy = a.Y - b.Y;
        return (float)Math.Sqrt(dx * dx + dy * dy);
    }

    static string TryDecodeBinary(bool[] bits, int w, int h)
    {
        List<Finder> finders = FindPatterns(bits, w, h);
        if (finders.Count < 3) return null;

        int limit = Math.Min(finders.Count, 12);
        for (int i = 0; i < limit - 2; i++)
        {
            for (int j = i + 1; j < limit - 1; j++)
            {
                for (int k = j + 1; k < limit; k++)
                {
                    Finder p0 = finders[i], p1 = finders[j], p2 = finders[k];
                    float maxS = Math.Max(p0.Size, Math.Max(p1.Size, p2.Size));
                    float minS = Math.Min(p0.Size, Math.Min(p1.Size, p2.Size));
                    if (maxS > minS * 1.8f) continue;

                    string res = TryDecodeTriple(bits, w, h, p0, p1, p2);
                    if (res != null) return res;
                }
            }
        }
        return null;
    }

    static string TryDecodeTriple(bool[] bits, int w, int h, Finder a, Finder b, Finder c)
    {
        float dab = Dist(a, b), dbc = Dist(b, c), dac = Dist(a, c);
        Finder tl, pa, pb;
        if (dbc >= dab && dbc >= dac) { tl = a; pa = b; pb = c; }
        else if (dac >= dab && dac >= dbc) { tl = b; pa = a; pb = c; }
        else { tl = c; pa = a; pb = b; }

        // Orient using cross product: (TR - TL) x (BL - TL) > 0 in screen coords (Y down)
        float cross = (pa.X - tl.X) * (pb.Y - tl.Y) - (pa.Y - tl.Y) * (pb.X - tl.X);
        Finder tr = cross < 0 ? pb : pa;
        Finder bl = cross < 0 ? pa : pb;

        float modSize = (tl.Size + tr.Size + bl.Size) / 3.0f;
        float dTop = Dist(tl, tr), dLeft = Dist(tl, bl);
        if (dTop < modSize * 10 || dLeft < modSize * 10) return null;

        int estDim = (int)Math.Round(((dTop / modSize) + (dLeft / modSize)) / 2.0f) + 7;
        int rem = estDim & 3;
        if (rem == 0) estDim++;
        else if (rem == 2) estDim--;
        else if (rem == 3) estDim += 2;
        if (estDim < 21) estDim = 21;
        if (estDim > 177) estDim = 177;

        int[] dimsToTry = new int[] { estDim, estDim - 4, estDim + 4 };
        foreach (int dim in dimsToTry)
        {
            if (dim < 21 || dim > 177 || ((dim - 17) & 3) != 0) continue;
            int version = (dim - 17) / 4;

            float estBRX = tr.X - tl.X + bl.X;
            float estBRY = tr.Y - tl.Y + bl.Y;

            // With alignment pattern refinement for version >= 2
            if (version >= 2)
            {
                float ratio = 1.0f - 3.0f / (dim - 7);
                float estAX = tl.X + ratio * (estBRX - tl.X);
                float estAY = tl.Y + ratio * (estBRY - tl.Y);
                float ax, ay;
                if (FindAlignment(bits, w, h, estAX, estAY, modSize, out ax, out ay))
                {
                    float[] mat = ComputeHomography(
                        3.5f, 3.5f, dim - 3.5f, 3.5f, dim - 6.5f, dim - 6.5f, 3.5f, dim - 3.5f,
                        tl.X, tl.Y, tr.X, tr.Y, ax, ay, bl.X, bl.Y);
                    if (mat != null)
                    {
                        string r1 = SampleAndDecode(bits, w, h, dim, mat);
                        if (r1 != null) return r1;
                    }
                }
            }

            // Fallback: 3-point affine using predicted BR corner
            float[] affine = ComputeHomography(
                3.5f, 3.5f, dim - 3.5f, 3.5f, dim - 3.5f, dim - 3.5f, 3.5f, dim - 3.5f,
                tl.X, tl.Y, tr.X, tr.Y, estBRX, estBRY, bl.X, bl.Y);
            if (affine != null)
            {
                string r2 = SampleAndDecode(bits, w, h, dim, affine);
                if (r2 != null) return r2;
            }
        }
        return null;
    }

    static bool FindAlignment(bool[] bits, int w, int h, float cx, float cy, float modSize, out float ax, out float ay)
    {
        ax = 0; ay = 0;
        int radius = (int)Math.Max(6, modSize * 5.0f);
        int x0 = Math.Max(0, (int)cx - radius), x1 = Math.Min(w - 1, (int)cx + radius);
        int y0 = Math.Max(0, (int)cy - radius), y1 = Math.Min(h - 1, (int)cy + radius);
        int maxCount = (int)Math.Max(4, modSize * 3.0f);

        float bestDist = float.MaxValue;
        bool found = false;
        int[] c = new int[3];
        for (int y = y0; y <= y1; y++)
        {
            Array.Clear(c, 0, 3);
            int state = 0;
            for (int x = x0; x <= x1; x++)
            {
                if (bits[y * w + x])
                {
                    if (state == 0) c[0]++;
                    else if (state == 1) { state = 2; c[2]++; }
                    else c[2]++;
                }
                else
                {
                    if (state == 0) { if (c[0] > 0) { state = 1; c[1]++; } }
                    else if (state == 1) c[1]++;
                    else
                    {
                        if (IsAlignRatio(c, modSize))
                        {
                            float candX = x - c[2] - c[1] / 2.0f;
                            float candY = CrossCheckAlignY(bits, w, h, y, (int)candX, maxCount, modSize);
                            if (candY >= 0)
                            {
                                float dx = candX - cx, dy = candY - cy;
                                float d = dx * dx + dy * dy;
                                if (d < bestDist) { bestDist = d; ax = candX; ay = candY; found = true; }
                            }
                        }
                        c[0] = c[2]; c[1] = 1; c[2] = 0; state = 1;
                    }
                }
            }
        }
        return found;
    }

    static bool IsAlignRatio(int[] c, float modSize)
    {
        if (c[0] == 0 || c[1] == 0 || c[2] == 0) return false;
        float maxVar = modSize * 0.7f;
        return Math.Abs(c[0] - modSize) < maxVar &&
               Math.Abs(c[1] - modSize) < maxVar &&
               Math.Abs(c[2] - modSize) < maxVar;
    }

    static float CrossCheckAlignY(bool[] bits, int w, int h, int startY, int cx, int maxCount, float modSize)
    {
        int[] c = new int[3];
        int y = startY;
        while (y >= 0 && GetBit(bits, w, h, cx, y) && c[1] <= maxCount) { c[1]++; y--; }
        if (y < 0 || c[1] > maxCount) return -1;
        while (y >= 0 && !GetBit(bits, w, h, cx, y) && c[0] <= maxCount) { c[0]++; y--; }
        if (c[0] > maxCount) return -1;
        y = startY + 1;
        while (y < h && GetBit(bits, w, h, cx, y) && c[1] <= maxCount) { c[1]++; y++; }
        if (y >= h || c[1] > maxCount) return -1;
        while (y < h && !GetBit(bits, w, h, cx, y) && c[2] <= maxCount) { c[2]++; y++; }
        if (c[2] > maxCount) return -1;
        return IsAlignRatio(c, modSize) ? (y - c[2] - c[1] / 2.0f) : -1;
    }

    // 3x3 homography mapping QR grid (sx, sy) -> image (dx, dy)
    static float[] SquareToQuad(float x0, float y0, float x1, float y1, float x2, float y2, float x3, float y3)
    {
        float dx3 = x0 - x1 + x2 - x3;
        float dy3 = y0 - y1 + y2 - y3;
        if (Math.Abs(dx3) < 1e-6f && Math.Abs(dy3) < 1e-6f)
            return new float[] { x1 - x0, y1 - y0, 0, x2 - x1, y2 - y1, 0, x0, y0, 1 };
        float dx1 = x1 - x2, dx2 = x3 - x2;
        float dy1 = y1 - y2, dy2 = y3 - y2;
        float denom = dx1 * dy2 - dx2 * dy1;
        if (Math.Abs(denom) < 1e-8f) return null;
        float a13 = (dx3 * dy2 - dx2 * dy3) / denom;
        float a23 = (dx1 * dy3 - dx3 * dy1) / denom;
        return new float[] {
            x1 - x0 + a13 * x1, y1 - y0 + a13 * y1, a13,
            x3 - x0 + a23 * x3, y3 - y0 + a23 * y3, a23,
            x0, y0, 1
        };
    }

    static float[] Adjoint(float[] m)
    {
        return new float[] {
            m[4]*m[8]-m[5]*m[7], m[2]*m[7]-m[1]*m[8], m[1]*m[5]-m[2]*m[4],
            m[5]*m[6]-m[3]*m[8], m[0]*m[8]-m[2]*m[6], m[2]*m[3]-m[0]*m[5],
            m[3]*m[7]-m[4]*m[6], m[1]*m[6]-m[0]*m[7], m[0]*m[4]-m[1]*m[3]
        };
    }

    static float[] MulMat(float[] a, float[] b)
    {
        return new float[] {
            a[0]*b[0]+a[1]*b[3]+a[2]*b[6], a[0]*b[1]+a[1]*b[4]+a[2]*b[7], a[0]*b[2]+a[1]*b[5]+a[2]*b[8],
            a[3]*b[0]+a[4]*b[3]+a[5]*b[6], a[3]*b[1]+a[4]*b[4]+a[5]*b[7], a[3]*b[2]+a[4]*b[5]+a[5]*b[8],
            a[6]*b[0]+a[7]*b[3]+a[8]*b[6], a[6]*b[1]+a[7]*b[4]+a[8]*b[7], a[6]*b[2]+a[7]*b[5]+a[8]*b[8]
        };
    }

    static float[] ComputeHomography(
        float x0, float y0, float x1, float y1, float x2, float y2, float x3, float y3,
        float u0, float v0, float u1, float v1, float u2, float v2, float u3, float v3)
    {
        float[] s2q = SquareToQuad(x0, y0, x1, y1, x2, y2, x3, y3);
        float[] q2d = SquareToQuad(u0, v0, u1, v1, u2, v2, u3, v3);
        if (s2q == null || q2d == null) return null;
        return MulMat(Adjoint(s2q), q2d);
    }

    static string SampleAndDecode(bool[] img, int w, int h, int dim, float[] mat)
    {
        bool[,] grid = new bool[dim, dim];
        for (int y = 0; y < dim; y++)
        {
            float sy = y + 0.5f;
            for (int x = 0; x < dim; x++)
            {
                float sx = x + 0.5f;
                float denom = mat[2] * sx + mat[5] * sy + mat[8];
                if (Math.Abs(denom) < 1e-8f) return null;
                int ix = (int)Math.Floor((mat[0] * sx + mat[3] * sy + mat[6]) / denom);
                int iy = (int)Math.Floor((mat[1] * sx + mat[4] * sy + mat[7]) / denom);
                if (ix < 0 || iy < 0 || ix >= w || iy >= h) return null;
                grid[y, x] = img[iy * w + ix];
            }
        }
        string res = DecodeMatrix(grid, dim);
        if (res != null) return res;

        // Fallback: 5-point majority vote per module (helps with glare/noise on webcam frames)
        float[] ox = new float[] { 0f, -0.22f, 0.22f, 0f, 0f };
        float[] oy = new float[] { 0f, 0f, 0f, -0.22f, 0.22f };
        for (int y = 0; y < dim; y++)
        {
            for (int x = 0; x < dim; x++)
            {
                int dark = 0;
                for (int k = 0; k < 5; k++)
                {
                    float sx = x + 0.5f + ox[k];
                    float sy = y + 0.5f + oy[k];
                    float denom = mat[2] * sx + mat[5] * sy + mat[8];
                    if (Math.Abs(denom) < 1e-8f) return null;
                    int ix = (int)Math.Floor((mat[0] * sx + mat[3] * sy + mat[6]) / denom);
                    int iy = (int)Math.Floor((mat[1] * sx + mat[4] * sy + mat[7]) / denom);
                    if (ix >= 0 && iy >= 0 && ix < w && iy < h && img[iy * w + ix]) dark++;
                }
                grid[y, x] = dark >= 3;
            }
        }
        return DecodeMatrix(grid, dim);
    }

    static int BitDiff(int a, int b)
    {
        int d = a ^ b, cnt = 0;
        while (d != 0) { cnt += d & 1; d >>= 1; }
        return cnt;
    }

    static int ReadFormatInfo(bool[,] g, int dim, out int ecl, out int mask)
    {
        ecl = 0; mask = 0;
        // Copy 1 (around TL finder, MSB bit 14 -> LSB bit 0): (8,0..5), (8,7), (8,8), (7,8), (5..0,8)
        int f1 = 0;
        for (int x = 0; x <= 5; x++) f1 = (f1 << 1) | (g[8, x] ? 1 : 0);
        f1 = (f1 << 1) | (g[8, 7] ? 1 : 0);
        f1 = (f1 << 1) | (g[8, 8] ? 1 : 0);
        f1 = (f1 << 1) | (g[7, 8] ? 1 : 0);
        for (int y = 5; y >= 0; y--) f1 = (f1 << 1) | (g[y, 8] ? 1 : 0);

        // Copy 2 (MSB bit 14 -> LSB bit 0): (8, dim-1..dim-7) bottom-left, (dim-8..dim-1, 8) top-right
        int f2 = 0;
        for (int y = dim - 1; y >= dim - 7; y--) f2 = (f2 << 1) | (g[y, 8] ? 1 : 0);
        for (int x = dim - 8; x < dim; x++) f2 = (f2 << 1) | (g[8, x] ? 1 : 0);

        int bestIdx = -1, bestDist = 4;
        for (int i = 0; i < 32; i++)
        {
            int d1 = BitDiff(f1, FormatTable[i]);
            if (d1 < bestDist) { bestDist = d1; bestIdx = i; }
            int d2 = BitDiff(f2, FormatTable[i]);
            if (d2 < bestDist) { bestDist = d2; bestIdx = i; }
        }
        if (bestIdx < 0) return -1;

        int rawEc = (bestIdx >> 3) & 3;
        // Map format bits to L=0, M=1, Q=2, H=3
        if (rawEc == 1) ecl = 0;
        else if (rawEc == 0) ecl = 1;
        else if (rawEc == 3) ecl = 2;
        else ecl = 3;
        mask = bestIdx & 7;
        return bestIdx;
    }

    static int[] AlignmentPositions(int ver)
    {
        if (ver == 1) return new int[0];
        int numAlign = ver / 7 + 2;
        int size = ver * 4 + 17;
        int step = (ver == 32) ? 26 : ((ver * 4 + numAlign * 2 + 1) / (numAlign * 2 - 2) * 2);
        int[] res = new int[numAlign];
        res[0] = 6;
        for (int i = numAlign - 1, pos = size - 7; i >= 1; i--, pos -= step)
            res[i] = pos;
        return res;
    }

    static bool[,] FunctionMask(int ver, int dim)
    {
        bool[,] fn = new bool[dim, dim];
        // Finders + separators + format info
        for (int y = 0; y < 9; y++)
            for (int x = 0; x < 9; x++) fn[y, x] = true;
        for (int y = 0; y < 9; y++)
            for (int x = dim - 8; x < dim; x++) fn[y, x] = true;
        for (int y = dim - 8; y < dim; y++)
            for (int x = 0; x < 9; x++) fn[y, x] = true;
        // Timing patterns
        for (int i = 0; i < dim; i++) { fn[6, i] = true; fn[i, 6] = true; }
        // Alignment patterns
        int[] align = AlignmentPositions(ver);
        for (int i = 0; i < align.Length; i++)
        {
            for (int j = 0; j < align.Length; j++)
            {
                if ((i == 0 && j == 0) || (i == 0 && j == align.Length - 1) || (i == align.Length - 1 && j == 0))
                    continue;
                int cy = align[i], cx = align[j];
                for (int dy = -2; dy <= 2; dy++)
                    for (int dx = -2; dx <= 2; dx++)
                        fn[cy + dy, cx + dx] = true;
            }
        }
        // Version info
        if (ver >= 7)
        {
            for (int i = 0; i < 6; i++)
                for (int j = 0; j < 3; j++)
                {
                    fn[i, dim - 11 + j] = true;
                    fn[dim - 11 + j, i] = true;
                }
        }
        return fn;
    }

    static bool MaskBit(int mask, int r, int c)
    {
        switch (mask)
        {
            case 0: return ((r + c) & 1) == 0;
            case 1: return (r & 1) == 0;
            case 2: return (c % 3) == 0;
            case 3: return ((r + c) % 3) == 0;
            case 4: return (((r / 2) + (c / 3)) & 1) == 0;
            case 5: return ((r * c) % 2 + (r * c) % 3) == 0;
            case 6: return ((((r * c) % 2 + (r * c) % 3) & 1) == 0);
            case 7: return ((((r + c) % 2 + (r * c) % 3) & 1) == 0);
            default: return false;
        }
    }

    static int NumRawDataModules(int ver)
    {
        int result = (16 * ver + 128) * ver + 64;
        if (ver >= 2)
        {
            int numAlign = ver / 7 + 2;
            result -= (25 * numAlign - 10) * numAlign - 55;
            if (ver >= 7) result -= 36;
        }
        return result;
    }

    static string DecodeMatrix(bool[,] grid, int dim)
    {
        int ver = (dim - 17) / 4;
        if (ver < 1 || ver > 40) return null;

        int ecl, mask;
        if (ReadFormatInfo(grid, dim, out ecl, out mask) < 0) return null;

        bool[,] isFn = FunctionMask(ver, dim);
        int rawCodewords = NumRawDataModules(ver) / 8;
        byte[] raw = new byte[rawCodewords];

        int byteIdx = 0, bitCount = 0, curByte = 0;
        bool up = true;
        for (int right = dim - 1; right >= 1; right -= 2)
        {
            if (right == 6) right = 5;
            for (int vert = 0; vert < dim; vert++)
            {
                int y = up ? (dim - 1 - vert) : vert;
                for (int j = 0; j < 2; j++)
                {
                    int x = right - j;
                    if (isFn[y, x]) continue;
                    bool bit = grid[y, x] ^ MaskBit(mask, y, x);
                    curByte = (curByte << 1) | (bit ? 1 : 0);
                    bitCount++;
                    if (bitCount == 8)
                    {
                        if (byteIdx < rawCodewords) raw[byteIdx++] = (byte)curByte;
                        bitCount = 0;
                        curByte = 0;
                    }
                }
            }
            up = !up;
        }

        int numBlocks = NumEcBlocks[ecl, ver];
        int ecLen = EcCodewordsPerBlock[ecl, ver];
        int numShort = numBlocks - (rawCodewords % numBlocks);
        int shortDataLen = (rawCodewords / numBlocks) - ecLen;

        byte[][] blocks = new byte[numBlocks][];
        int[] dataLens = new int[numBlocks];
        for (int i = 0; i < numBlocks; i++)
        {
            dataLens[i] = shortDataLen + (i < numShort ? 0 : 1);
            blocks[i] = new byte[dataLens[i] + ecLen];
        }

        int pos = 0;
        for (int j = 0; j < shortDataLen + 1; j++)
        {
            for (int i = 0; i < numBlocks; i++)
            {
                if (j < dataLens[i]) blocks[i][j] = raw[pos++];
            }
        }
        for (int j = 0; j < ecLen; j++)
        {
            for (int i = 0; i < numBlocks; i++)
                blocks[i][dataLens[i] + j] = raw[pos++];
        }

        List<byte> data = new List<byte>();
        for (int i = 0; i < numBlocks; i++)
        {
            if (!RsCorrect(blocks[i], ecLen)) return null;
            for (int j = 0; j < dataLens[i]; j++) data.Add(blocks[i][j]);
        }

        return ParseBitStream(data.ToArray(), ver);
    }

    static bool RsCorrect(byte[] codeword, int ecLen)
    {
        int n = codeword.Length;
        int[] syn = new int[ecLen];
        bool hasError = false;
        for (int i = 0; i < ecLen; i++)
        {
            int val = 0;
            int alpha = GfExp[i];
            for (int j = 0; j < n; j++)
                val = GfMul(val, alpha) ^ codeword[j];
            syn[i] = val;
            if (val != 0) hasError = true;
        }
        if (!hasError) return true;

        // Berlekamp-Massey
        int[] C = new int[ecLen + 1]; C[0] = 1;
        int[] B = new int[ecLen + 1]; B[0] = 1;
        int L = 0, m = 1, b = 1;
        for (int step = 0; step < ecLen; step++)
        {
            int d = syn[step];
            for (int i = 1; i <= L; i++)
                d ^= GfMul(C[i], syn[step - i]);
            if (d == 0) { m++; }
            else
            {
                int[] T = (int[])C.Clone();
                int coef = GfDiv(d, b);
                for (int i = 0; i + m <= ecLen; i++)
                    C[i + m] ^= GfMul(coef, B[i]);
                if (2 * L <= step)
                {
                    L = step + 1 - L;
                    B = T;
                    b = d;
                    m = 1;
                }
                else { m++; }
            }
        }
        if (L > ecLen / 2) return false;

        // Chien search
        List<int> errPos = new List<int>();
        for (int i = 0; i < n; i++)
        {
            int xInv = GfExp[(255 - (i % 255)) % 255];
            int eval = 0;
            int xp = 1;
            for (int j = 0; j <= L; j++)
            {
                eval ^= GfMul(C[j], xp);
                xp = GfMul(xp, xInv);
            }
            if (eval == 0) errPos.Add(i);
        }
        if (errPos.Count != L) return false;

        // Error evaluator Omega(x) = S(x) * Lambda(x) mod x^ecLen
        int[] omega = new int[ecLen];
        for (int i = 0; i < ecLen; i++)
        {
            int sum = 0;
            for (int j = 0; j <= L && j <= i; j++)
                sum ^= GfMul(syn[i - j], C[j]);
            omega[i] = sum;
        }

        // Forney's algorithm
        foreach (int p in errPos)
        {
            int xInv = GfExp[(255 - (p % 255)) % 255];
            int x = GfExp[p % 255];
            int num = 0, xp = 1;
            for (int j = 0; j < ecLen; j++)
            {
                num ^= GfMul(omega[j], xp);
                xp = GfMul(xp, xInv);
            }
            int den = 0;
            int xInv2 = GfMul(xInv, xInv);
            xp = 1;
            for (int j = 1; j <= L; j += 2)
            {
                den ^= GfMul(C[j], xp);
                xp = GfMul(xp, xInv2);
            }
            if (den == 0) return false;
            int mag = GfMul(x, GfDiv(num, den));
            codeword[n - 1 - p] ^= (byte)mag;
        }

        // Verify syndromes are zero
        for (int i = 0; i < ecLen; i++)
        {
            int val = 0;
            int alpha = GfExp[i];
            for (int j = 0; j < n; j++)
                val = GfMul(val, alpha) ^ codeword[j];
            if (val != 0) return false;
        }
        return true;
    }

    class BitReader
    {
        readonly byte[] data;
        int bitPos;
        public BitReader(byte[] data) { this.data = data; }
        public int Remaining { get { return data.Length * 8 - bitPos; } }
        public int Read(int count)
        {
            int v = 0;
            for (int i = 0; i < count; i++)
            {
                if (bitPos >= data.Length * 8) return -1;
                v = (v << 1) | ((data[bitPos >> 3] >> (7 - (bitPos & 7))) & 1);
                bitPos++;
            }
            return v;
        }
    }

    static string ParseBitStream(byte[] data, int ver)
    {
        BitReader br = new BitReader(data);
        StringBuilder sb = new StringBuilder();
        while (br.Remaining >= 4)
        {
            int mode = br.Read(4);
            if (mode == 0) break; // terminator
            if (mode == 7) // ECI
            {
                int b1 = br.Read(8);
                if (b1 < 0) break;
                if ((b1 & 0x80) != 0)
                {
                    if ((b1 & 0xC0) == 0x80) br.Read(8);
                    else if ((b1 & 0xE0) == 0xC0) br.Read(16);
                }
            }
            else if (mode == 3) // structured append
            {
                br.Read(16);
            }
            else if (mode == 1) // Numeric
            {
                int ccBits = ver <= 9 ? 10 : (ver <= 26 ? 12 : 14);
                int count = br.Read(ccBits);
                if (count < 0) return null;
                while (count >= 3)
                {
                    int v = br.Read(10);
                    if (v < 0 || v >= 1000) return null;
                    sb.Append(v.ToString("D3"));
                    count -= 3;
                }
                if (count == 2)
                {
                    int v = br.Read(7);
                    if (v < 0 || v >= 100) return null;
                    sb.Append(v.ToString("D2"));
                }
                else if (count == 1)
                {
                    int v = br.Read(4);
                    if (v < 0 || v >= 10) return null;
                    sb.Append((char)('0' + v));
                }
            }
            else if (mode == 2) // Alphanumeric
            {
                int ccBits = ver <= 9 ? 9 : (ver <= 26 ? 11 : 13);
                int count = br.Read(ccBits);
                if (count < 0) return null;
                while (count >= 2)
                {
                    int v = br.Read(11);
                    if (v < 0 || v >= 45 * 45) return null;
                    sb.Append(AlphanumericChars[v / 45]);
                    sb.Append(AlphanumericChars[v % 45]);
                    count -= 2;
                }
                if (count == 1)
                {
                    int v = br.Read(6);
                    if (v < 0 || v >= 45) return null;
                    sb.Append(AlphanumericChars[v]);
                }
            }
            else if (mode == 4) // Byte (UTF-8)
            {
                int ccBits = ver <= 9 ? 8 : 16;
                int count = br.Read(ccBits);
                if (count < 0 || count * 8 > br.Remaining) return null;
                byte[] buf = new byte[count];
                for (int i = 0; i < count; i++)
                {
                    int b = br.Read(8);
                    if (b < 0) return null;
                    buf[i] = (byte)b;
                }
                sb.Append(Encoding.UTF8.GetString(buf));
            }
            else if (mode == 8) // Kanji (consume bits safely)
            {
                int ccBits = ver <= 9 ? 8 : (ver <= 26 ? 10 : 12);
                int count = br.Read(ccBits);
                if (count < 0 || count * 13 > br.Remaining) return null;
                for (int i = 0; i < count; i++) br.Read(13);
            }
            else
            {
                return null;
            }
        }
        return sb.Length > 0 ? sb.ToString() : null;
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
    public static readonly Font Timer = new Font("Segoe UI", 20f, FontStyle.Bold, GraphicsUnit.Pixel);
    public static readonly Font Body = new Font("Segoe UI", 14f, FontStyle.Regular, GraphicsUnit.Pixel);
    public static readonly Font Small = new Font("Segoe UI Semibold", 13f, FontStyle.Regular, GraphicsUnit.Pixel);
}

static class Art
{
    // "2FA" in crisp square blocky pixel fonts:
    // 3x5 for >= 22px (2px+ bold strokes), 4x5 for 16-21px (wider horizontal bars, much sharper)
    static readonly string[][] Glyphs3 = new string[][]
    {
        new string[] { "###", "..#", "###", "#..", "###" },   // 2
        new string[] { "###", "#..", "###", "#..", "#.." },   // F
        new string[] { "###", "#.#", "###", "#.#", "#.#" }    // A
    };

    static readonly string[][] Glyphs4 = new string[][]
    {
        new string[] { "####", "...#", "####", "#...", "####" }, // 2
        new string[] { "####", "#...", "####", "#...", "#..." }, // F
        new string[] { "####", "#..#", "####", "#..#", "#..#" }  // A
    };

    // Draws the label as crisp pixel-aligned filled cells, centred inside 'area'
    static void DrawLabel(Graphics g, Rectangle area, Color color)
    {
        const int rows = 5;
        string[][] glyphs;
        int gw, cols, cw, totalH;

        if (area.Width >= 22)
        {
            glyphs = Glyphs3;
            gw = 3;
            cols = 11; // 3 * 3 + 2 gaps
            cw = Math.Max(1, area.Width / cols);
            totalH = Math.Min(area.Height - (area.Height >= 20 ? 2 : 0), Math.Max(rows, (int)Math.Round(cw * rows * 1.65)));
        }
        else if (area.Width >= 14)
        {
            glyphs = Glyphs4;
            gw = 4;
            cols = 14; // 3 * 4 + 2 gaps
            cw = 1;
            totalH = Math.Min(area.Height - 2, Math.Max(10, (int)Math.Round(area.Height * 0.74)));
        }
        else
        {
            glyphs = Glyphs3;
            gw = 3;
            cols = 11;
            cw = 1;
            totalH = Math.Min(area.Height, Math.Max(5, (int)Math.Round(area.Height * 0.75)));
        }

        // Distribute height across 5 rows, favoring open vertical stem rows (1 and 3) first
        int baseH = totalH / rows;
        int rem = totalH % rows;
        int[] order = new int[] { 1, 3, 0, 4, 2 };
        int[] rh = new int[] { baseH, baseH, baseH, baseH, baseH };
        for (int k = 0; k < rem; k++) rh[order[k]]++;

        int usedH = 0;
        for (int r = 0; r < rows; r++) usedH += rh[r];
        int x0 = area.X + (area.Width - cols * cw) / 2;
        int y0 = area.Y + (area.Height - usedH) / 2;

        SmoothingMode old = g.SmoothingMode;
        g.SmoothingMode = SmoothingMode.None;
        using (SolidBrush brush = new SolidBrush(color))
        {
            for (int gi = 0; gi < glyphs.Length; gi++)
            {
                int cy = y0;
                for (int r = 0; r < rows; r++)
                {
                    int h = rh[r];
                    for (int c = 0; c < gw; c++)
                        if (glyphs[gi][r][c] == '#')
                            g.FillRectangle(brush, x0 + (gi * (gw + 1) + c) * cw, cy, cw, h);
                    cy += h;
                }
            }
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

    public static void DrawClipboardCheck(Bitmap bmp, Rectangle area, Color color)
    {
        DrawClipboardInternal(bmp, area, color, true);
    }

    public static void DrawClipboard(Bitmap bmp, Rectangle area, Color color)
    {
        DrawClipboardInternal(bmp, area, color, false);
    }

    static void DrawClipboardInternal(Bitmap bmp, Rectangle area, Color color, bool withCheck)
    {
        int s = Math.Min(area.Width, area.Height);
        if (s < 8) return;
        int ox = area.X + (area.Width - s) / 2;
        int oy = area.Y + (area.Height - s) / 2;

        int stroke = Math.Max(1, (int)Math.Round(s / 13.5));
        int bw = Math.Max(8, (int)Math.Round(s * 0.75));
        if ((s - bw) % 2 == 1) bw--;
        int bx = ox + (s - bw) / 2;
        int by = oy + Math.Max(stroke + 1, (int)Math.Round(s * 0.17));
        int bh = s - (by - oy) - (s <= 18 ? 0 : Math.Max(0, (int)Math.Round(s * 0.03)));

        int clipW = Math.Max(4, (int)Math.Round(bw * 0.50));
        if ((bw - clipW) % 2 == 1) clipW++;
        int clipX = bx + (bw - clipW) / 2;
        int clipH = Math.Max(3, (int)Math.Round(s * 0.18));
        int clipY = oy + Math.Max(1, (by - oy) - Math.Max(1, (int)Math.Round(s * 0.09)));

        int nubW = Math.Max(2, (int)Math.Round(clipW * 0.55));
        if ((clipW - nubW) % 2 == 1) nubW++;
        int nubX = clipX + (clipW - nubW) / 2;
        int nubH = Math.Max(1, clipY - oy);

        using (Graphics g = Graphics.FromImage(bmp))
        {
            g.Clear(Color.Transparent);
            g.SmoothingMode = SmoothingMode.None;
            using (SolidBrush brush = new SolidBrush(color))
            {
                // Board outline
                g.FillRectangle(brush, bx, by, bw, stroke);
                g.FillRectangle(brush, bx, by + bh - stroke, bw, stroke);
                g.FillRectangle(brush, bx, by, stroke, bh);
                g.FillRectangle(brush, bx + bw - stroke, by, stroke, bh);

                // Clear small side notches on top edge so the clip separates cleanly
                int gap = stroke >= 2 ? Math.Max(1, stroke / 2) : 1;
                int yStart = Math.Max(0, by);
                int yEnd = Math.Min(bmp.Height, by + stroke);
                for (int py = yStart; py < yEnd; py++)
                {
                    for (int px = Math.Max(bx + stroke, clipX - gap); px < Math.Min(bmp.Width, clipX); px++)
                        if (px >= 0) bmp.SetPixel(px, py, Color.Transparent);
                    for (int px = Math.Max(0, clipX + clipW); px < Math.Min(bmp.Width, Math.Min(bx + bw - stroke, clipX + clipW + gap)); px++)
                        bmp.SetPixel(px, py, Color.Transparent);
                }

                // Solid top clip + raised nub
                g.FillRectangle(brush, nubX, oy, nubW, nubH);
                g.FillRectangle(brush, clipX, clipY, clipW, clipH);

                if (withCheck)
                {
                    int ctop = Math.Max(by + stroke, clipY + clipH);
                    int cbot = by + bh - stroke;
                    int cleft = bx + stroke;
                    int cright = bx + bw - stroke;
                    int cw = cright - cleft;
                    int ch = cbot - ctop;
                    if (cw < 4 || ch < 4) return;
                    g.SmoothingMode = SmoothingMode.AntiAlias;
                    float penW = Math.Max(1.5f, s * 0.096f);
                    using (Pen pen = new Pen(color, penW))
                    {
                        pen.StartCap = LineCap.Round;
                        pen.EndCap = LineCap.Round;
                        pen.LineJoin = LineJoin.Round;
                        PointF p1 = new PointF(cleft + cw * 0.16f, ctop + ch * 0.52f);
                        PointF p2 = new PointF(cleft + cw * 0.42f, ctop + ch * 0.76f);
                        PointF p3 = new PointF(cleft + cw * 0.85f, ctop + ch * 0.22f);
                        g.DrawLines(pen, new PointF[] { p1, p2, p3 });
                    }
                    return;
                }

                // Text lines centered vertically inside the board
                int padX = stroke + Math.Max(1, (int)Math.Round(s * 0.08));
                int lx = bx + padX;
                int lw = (bx + bw - padX) - lx;
                int itop = Math.Max(by + stroke, clipY + clipH) + Math.Max(1, (int)Math.Round(s * 0.08));
                int ibot = by + bh - stroke - Math.Max(1, (int)Math.Round(s * 0.08));
                int ih = ibot - itop;
                int lh = stroke;
                if (lw < 2 || ih < lh) return;
                if (ih >= 3 * lh + 2)
                {
                    int lineGap = Math.Max(1, (ih - 3 * lh) / 2);
                    int blockH = 3 * lh + 2 * lineGap;
                    int y0 = itop + (ih - blockH) / 2;
                    g.FillRectangle(brush, lx, y0, lw, lh);
                    g.FillRectangle(brush, lx, y0 + lh + lineGap, lw, lh);
                    g.FillRectangle(brush, lx, y0 + 2 * (lh + lineGap), Math.Max(2, (int)Math.Round(lw * 0.65)), lh);
                }
                else if (ih >= 2 * lh + 1)
                {
                    int lineGap = Math.Max(1, ih - 2 * lh);
                    int y0 = itop + (ih - (2 * lh + lineGap)) / 2;
                    g.FillRectangle(brush, lx, y0, lw, lh);
                    g.FillRectangle(brush, lx, y0 + lh + lineGap, Math.Max(2, (int)Math.Round(lw * 0.70)), lh);
                }
                else
                {
                    g.FillRectangle(brush, lx, itop + (ih - lh) / 2, lw, lh);
                }
            }
        }
    }

    static Icon IconFromBitmap(Bitmap bmp)
    {
        IntPtr hIcon = bmp.GetHicon();
        try
        {
            using (Icon temp = Icon.FromHandle(hIcon))
                return (Icon)temp.Clone();
        }
        finally
        {
            Win32.DestroyIcon(hIcon);
        }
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
            return IconFromBitmap(bmp);
        }
    }

    static double ClipAlphaAt(double t, double holdFrac)
    {
        if (t <= holdFrac) return 1.0;
        double p = (t - holdFrac) / (1.0 - holdFrac);
        if (p < 0.0) p = 0.0;
        if (p > 1.0) p = 1.0;
        return 1.0 - p * p * (3.0 - 2.0 * p);
    }

    static void RenderPulsingClipboardFrame(Bitmap labelBmp, Bitmap clipBmp, Bitmap outBmp, int s, bool lightTaskbar, double t, double holdFrac)
    {
        double ca = ClipAlphaAt(t, holdFrac);
        double la = 1.0 - ca;
        Color fg = lightTaskbar ? Color.FromArgb(24, 24, 24) : Color.White;

        // 4 punchy pulses over 3.0s (0.75s each)
        const double cycles = 4.0;
        double wave = 0.5 + 0.5 * Math.Cos(2.0 * Math.PI * cycles * t);
        double beat = Math.Pow(wave, 0.8);

        double loR = lightTaskbar ? 15.0 : 35.0;
        double loG = lightTaskbar ? 70.0 : 100.0;
        double loB = lightTaskbar ? 195.0 : 235.0;
        double hiR = lightTaskbar ? 55.0 : 150.0;
        double hiG = lightTaskbar ? 150.0 : 215.0;
        double hiB = 255.0;

        double fillR = lightTaskbar ? 40.0 : 60.0;
        double fillG = lightTaskbar ? 130.0 : 135.0;
        double fillB = lightTaskbar ? 245.0 : 255.0;
        double glowR = lightTaskbar ? 45.0 : 80.0;
        double glowG = lightTaskbar ? 135.0 : 155.0;
        double glowB = lightTaskbar ? 250.0 : 255.0;

        double cr = loR + (hiR - loR) * beat;
        double cg = loG + (hiG - loG) * beat;
        double cb = loB + (hiB - loB) * beat;

        double clipStrength = ca * (0.76 + 0.24 * beat);
        double fillAlpha = ca * (0.14 + 0.30 * beat);
        double glowStrength = ca * beat * (lightTaskbar ? 0.28 : 0.42);

        // Clipboard board interior rect (mirrors DrawClipboard)
        int stroke = Math.Max(1, (int)Math.Round(s / 13.5));
        int bw = Math.Max(8, (int)Math.Round(s * 0.75));
        if ((s - bw) % 2 == 1) bw--;
        int bx = (s - bw) / 2;
        int by = Math.Max(stroke + 1, (int)Math.Round(s * 0.17));
        int bh = s - by - (s <= 18 ? 0 : Math.Max(0, (int)Math.Round(s * 0.03)));

        for (int y = 0; y < s; y++)
        {
            for (int x = 0; x < s; x++)
            {
                bool inBoard = (x >= bx && x < bx + bw && y >= by && y < by + bh);

                // Soft 4-connected outer glow only outside the board silhouette
                double glowCov = 0.0;
                if (!inBoard && glowStrength > 0.02)
                {
                    int maxA = 0;
                    if (x > 0) { int na = clipBmp.GetPixel(x - 1, y).A; if (na > maxA) maxA = na; }
                    if (x + 1 < s) { int na = clipBmp.GetPixel(x + 1, y).A; if (na > maxA) maxA = na; }
                    if (y > 0) { int na = clipBmp.GetPixel(x, y - 1).A; if (na > maxA) maxA = na; }
                    if (y + 1 < s) { int na = clipBmp.GetPixel(x, y + 1).A; if (na > maxA) maxA = na; }
                    glowCov = (maxA / 255.0) * glowStrength;
                }

                double r = 0.0, g = 0.0, b = 0.0, a = 0.0;
                if (glowCov > 0.0)
                {
                    r = glowR * glowCov;
                    g = glowG * glowCov;
                    b = glowB * glowCov;
                    a = glowCov;
                }

                if (fillAlpha > 0.0 && inBoard)
                {
                    double inv = 1.0 - fillAlpha;
                    r = fillR * fillAlpha + r * inv;
                    g = fillG * fillAlpha + g * inv;
                    b = fillB * fillAlpha + b * inv;
                    a = fillAlpha + a * inv;
                }

                double cA = (clipBmp.GetPixel(x, y).A / 255.0) * clipStrength;
                double lA = (labelBmp.GetPixel(x, y).A / 255.0) * la;

                if (cA > 0.0 && lA > 0.0)
                {
                    double totA = Math.Min(1.0, cA + lA);
                    double clW = cA / (cA + lA);
                    double fgW = lA / (cA + lA);
                    double mr = cr * clW + fg.R * fgW;
                    double mg = cg * clW + fg.G * fgW;
                    double mb = cb * clW + fg.B * fgW;
                    double inv = 1.0 - totA;
                    r = mr * totA + r * inv;
                    g = mg * totA + g * inv;
                    b = mb * totA + b * inv;
                    a = totA + a * inv;
                }
                else if (cA > 0.0)
                {
                    double inv = 1.0 - cA;
                    r = cr * cA + r * inv;
                    g = cg * cA + g * inv;
                    b = cb * cA + b * inv;
                    a = cA + a * inv;
                }
                else if (lA > 0.0)
                {
                    double inv = 1.0 - lA;
                    r = fg.R * lA + r * inv;
                    g = fg.G * lA + g * inv;
                    b = fg.B * lA + b * inv;
                    a = lA + a * inv;
                }

                if (a > 0.004)
                {
                    int rr = (int)Math.Min(255.0, Math.Max(0.0, Math.Round(r / a)));
                    int gg = (int)Math.Min(255.0, Math.Max(0.0, Math.Round(g / a)));
                    int bb = (int)Math.Min(255.0, Math.Max(0.0, Math.Round(b / a)));
                    int aa = (int)Math.Min(255.0, Math.Max(0.0, Math.Round(a * 255.0)));
                    outBmp.SetPixel(x, y, Color.FromArgb(aa, rr, gg, bb));
                }
                else
                {
                    outBmp.SetPixel(x, y, Color.Transparent);
                }
            }
        }
    }

    // Pre-rendered animation frames: index 0 = resting "2FA", indices 1..animFrames = pulsing blue clipboard fading back to "2FA".
    public static Icon[] TrayIconFrames(bool lightTaskbar, int animFrames, double holdFrac)
    {
        int s = SystemInformation.SmallIconSize.Width;
        if (s < 16) s = 16;
        Color fg = lightTaskbar ? Color.FromArgb(24, 24, 24) : Color.White;
        Icon[] frames = new Icon[animFrames + 1];
        using (Bitmap labelBmp = new Bitmap(s, s))
        using (Bitmap clipBmp = new Bitmap(s, s))
        using (Bitmap outBmp = new Bitmap(s, s))
        {
            using (Graphics g = Graphics.FromImage(labelBmp))
            {
                g.Clear(Color.Transparent);
                DrawLabel(g, new Rectangle(0, 0, s, s), fg);
            }
            DrawClipboard(clipBmp, new Rectangle(0, 0, s, s), Color.White);
            frames[0] = IconFromBitmap(labelBmp);

            for (int step = 1; step <= animFrames; step++)
            {
                double t = (double)(step - 1) / animFrames;
                RenderPulsingClipboardFrame(labelBmp, clipBmp, outBmp, s, lightTaskbar, t, holdFrac);
                frames[step] = IconFromBitmap(outBmp);
            }
        }
        return frames;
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

// One control paints every row edge-to-edge (name, code).
class CodeList : Panel
{
    public const int RowW = 278;
    public const int RowH = 62;
    const double CopiedIconDurationSec = 5.0;
    const int CopiedIconSize = 20;
    const int DeleteIconSize = 20;
    const int IconGap = 6;
    const int IconRightMargin = 14;
    const double HoverAnimSec = 0.18;
    static readonly DateTime Epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
    static readonly TextFormatFlags LeftFlags = TextFormatFlags.Left | TextFormatFlags.VerticalCenter |
        TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine;

    public List<Account> Items = new List<Account>();
    public int Selected = -1;
    public Palette Pal = Palette.Light;
    public event Action<Account> RowActivated;
    public event Action<Account> DeleteRequested;
    public event Action<Account, Point> RowContextMenuRequested;
    public event Action<char> KeyCharTyped;
    public event Action UserClicked;
    int scrollOffset = 0;
    Account copiedAccount;
    double copiedUntil = 0.0;
    Account hoveredAccount;
    bool hoverOnDelete;
    readonly Dictionary<Account, float> reveal = new Dictionary<Account, float>();
    double lastAnimTime = NowSeconds();
    readonly ToolTip deleteTip = new ToolTip();
    bool deleteTipShown;
    Bitmap copiedIconDark;
    Bitmap copiedIconLight;

    public void MarkCopied(Account a)
    {
        copiedAccount = a;
        copiedUntil = NowSeconds() + CopiedIconDurationSec;
        Invalidate();
    }

    public void ClearCopiedIfSame(Account a)
    {
        if (copiedAccount != null && object.ReferenceEquals(copiedAccount, a))
        {
            copiedAccount = null;
            copiedUntil = 0.0;
            Invalidate();
        }
    }

    public void RemoveRevealState(Account a)
    {
        bool changed = false;
        if (a != null && reveal.Remove(a)) changed = true;
        if (hoveredAccount != null && object.ReferenceEquals(hoveredAccount, a))
        {
            hoveredAccount = null;
            hoverOnDelete = false;
            SetDeleteTooltip(false);
            changed = true;
        }
        if (changed) Invalidate();
    }

    public void ResetHover()
    {
        if (hoveredAccount == null && !hoverOnDelete) return;
        hoveredAccount = null;
        hoverOnDelete = false;
        SetDeleteTooltip(false);
        Cursor = Cursors.Default;
        Invalidate();
    }

    void SetDeleteTooltip(bool show)
    {
        if (show == deleteTipShown) return;
        deleteTipShown = show;
        try { deleteTip.SetToolTip(this, show ? "Delete account" : null); }
        catch (ObjectDisposedException) { }
    }

    static float EaseOutCubic(float t)
    {
        float inv = 1f - t;
        return 1f - inv * inv * inv;
    }

    static Rectangle TrashIconRect(int rowY)
    {
        return new Rectangle(
            RowW - IconRightMargin - DeleteIconSize,
            rowY + (RowH - DeleteIconSize) / 2,
            DeleteIconSize,
            DeleteIconSize);
    }

    static Rectangle TrashHitRect(int rowY)
    {
        return new Rectangle(
            RowW - IconRightMargin - DeleteIconSize - 6,
            rowY + (RowH - 32) / 2,
            DeleteIconSize + 12,
            32);
    }

    public void TickAnimation()
    {
        double now = NowSeconds();
        double dt = now - lastAnimTime;
        lastAnimTime = now;
        if (dt <= 0.0 || dt > 0.25) dt = 0.045;
        float step = (float)(dt / HoverAnimSec);
        bool changed = false;

        if (hoveredAccount != null && !reveal.ContainsKey(hoveredAccount))
            reveal[hoveredAccount] = 0f;

        if (reveal.Count > 0)
        {
            List<Account> keys = new List<Account>(reveal.Keys);
            for (int k = 0; k < keys.Count; k++)
            {
                Account acc = keys[k];
                float cur = reveal[acc];
                bool isTarget = hoveredAccount != null && object.ReferenceEquals(acc, hoveredAccount);
                if (isTarget)
                {
                    if (cur < 1f)
                    {
                        float nxt = cur + step;
                        reveal[acc] = nxt >= 1f ? 1f : nxt;
                        changed = true;
                    }
                }
                else
                {
                    float nxt = cur - step;
                    if (nxt <= 0f)
                        reveal.Remove(acc);
                    else
                        reveal[acc] = nxt;
                    changed = true;
                }
            }
        }

        if (changed) Invalidate();
    }

    public void CheckCopyExpired()
    {
        if (copiedAccount != null && NowSeconds() >= copiedUntil)
        {
            copiedAccount = null;
            copiedUntil = 0.0;
            Invalidate();
        }
    }

    Bitmap GetCopiedIcon(bool darkBg)
    {
        if (darkBg)
        {
            if (copiedIconLight == null)
            {
                copiedIconLight = new Bitmap(CopiedIconSize, CopiedIconSize);
                Art.DrawClipboardCheck(copiedIconLight, new Rectangle(0, 0, CopiedIconSize, CopiedIconSize), Color.White);
            }
            return copiedIconLight;
        }
        if (copiedIconDark == null)
        {
            copiedIconDark = new Bitmap(CopiedIconSize, CopiedIconSize);
            Art.DrawClipboardCheck(copiedIconDark, new Rectangle(0, 0, CopiedIconSize, CopiedIconSize), Color.FromArgb(24, 24, 24));
        }
        return copiedIconDark;
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            if (copiedIconDark != null) { copiedIconDark.Dispose(); copiedIconDark = null; }
            if (copiedIconLight != null) { copiedIconLight.Dispose(); copiedIconLight = null; }
            deleteTip.Dispose();
        }
        base.Dispose(disposing);
    }

    public CodeList()
    {
        SetStyle(ControlStyles.Selectable | ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                 ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
        TabStop = true;
    }

    int MaxScroll()
    {
        return MaxScroll(Height);
    }

    int MaxScroll(int viewportH)
    {
        return Math.Max(0, Items.Count * RowH - viewportH);
    }

    void ClampScroll()
    {
        ClampScroll(Height);
    }

    void ClampScroll(int viewportH)
    {
        int max = MaxScroll(viewportH);
        if (scrollOffset < 0) scrollOffset = 0;
        if (scrollOffset > max) scrollOffset = max;
    }

    void EnsureVisible(int index, int viewportH)
    {
        if (index < 0 || index >= Items.Count) return;
        int top = index * RowH;
        int bottom = top + RowH;
        if (top < scrollOffset) scrollOffset = top;
        else if (viewportH > 0 && bottom > scrollOffset + viewportH) scrollOffset = bottom - viewportH;
        ClampScroll(viewportH);
    }

    public static double NowSeconds()
    {
        return (DateTime.UtcNow - Epoch).TotalSeconds;
    }

    public void SelectRow(int index)
    {
        SelectRow(index, Height);
    }

    public void SelectRow(int index, int viewportH)
    {
        if (Items.Count == 0) { Selected = -1; scrollOffset = 0; Invalidate(); return; }
        if (index < 0) index = 0;
        if (index >= Items.Count) index = Items.Count - 1;
        Selected = index;
        EnsureVisible(Selected, viewportH);
        Invalidate();
    }

    public void ActivateSelected()
    {
        if (Selected >= 0 && Selected < Items.Count && RowActivated != null) RowActivated(Items[Selected]);
    }

    void UpdateHoverAt(Point p)
    {
        int i = (p.Y + scrollOffset) / RowH;
        Account nextAcc = (i >= 0 && i < Items.Count) ? Items[i] : null;
        bool nextDel = nextAcc != null && TrashHitRect(i * RowH - scrollOffset).Contains(p);
        bool changed = !object.ReferenceEquals(hoveredAccount, nextAcc) || hoverOnDelete != nextDel;
        hoveredAccount = nextAcc;
        hoverOnDelete = nextDel;
        Cursor = nextAcc != null ? Cursors.Hand : Cursors.Default;
        SetDeleteTooltip(nextDel);
        if (changed) Invalidate();
    }

    protected override void OnMouseWheel(MouseEventArgs e)
    {
        base.OnMouseWheel(e);
        if (MaxScroll() <= 0) return;
        scrollOffset += (e.Delta > 0) ? -RowH : RowH;
        ClampScroll();
        UpdateHoverAt(PointToClient(Cursor.Position));
        Invalidate();
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        base.OnMouseDown(e);
        int i = (e.Y + scrollOffset) / RowH;
        if (i < 0 || i >= Items.Count) return;
        if (e.Button == MouseButtons.Right)
        {
            if (UserClicked != null) UserClicked();
            Focus();
            SelectRow(i);
            if (RowContextMenuRequested != null)
                RowContextMenuRequested(Items[i], PointToScreen(e.Location));
            return;
        }
        if (e.Button != MouseButtons.Left) return;
        if (TrashHitRect(i * RowH - scrollOffset).Contains(e.Location))
        {
            if (UserClicked != null) UserClicked();
            if (DeleteRequested != null) DeleteRequested(Items[i]);
            return;
        }
        if (UserClicked != null) UserClicked();
        Focus();
        SelectRow(i);
        ActivateSelected();
    }

    protected override void OnKeyPress(KeyPressEventArgs e)
    {
        if (KeyCharTyped != null)
        {
            KeyCharTyped(e.KeyChar);
            e.Handled = true;
            return;
        }
        base.OnKeyPress(e);
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        base.OnMouseMove(e);
        UpdateHoverAt(e.Location);
    }

    protected override void OnMouseLeave(EventArgs e)
    {
        base.OnMouseLeave(e);
        ResetHover();
    }

    static string Group(string code)
    {
        return code.Length == 6 ? code.Substring(0, 3) + " " + code.Substring(3) : code;
    }

    static void DrawTrashIcon(Graphics g, float x, float y, float size, Color color)
    {
        float cx = x + size / 2f;
        float cy = y + size / 2f;
        SmoothingMode prev = g.SmoothingMode;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        using (Pen p = new Pen(color, 1.6f))
        {
            p.StartCap = LineCap.Round;
            p.EndCap = LineCap.Round;
            p.LineJoin = LineJoin.Round;
            // Lid handle
            g.DrawLines(p, new PointF[] {
                new PointF(cx - 2.5f, cy - 4f),
                new PointF(cx - 2.5f, cy - 6.5f),
                new PointF(cx + 2.5f, cy - 6.5f),
                new PointF(cx + 2.5f, cy - 4f)
            });
            // Lid line
            g.DrawLine(p, cx - 6f, cy - 4f, cx + 6f, cy - 4f);
            // Tapered bin body
            g.DrawLines(p, new PointF[] {
                new PointF(cx - 4.5f, cy - 4f),
                new PointF(cx - 3.8f, cy + 6f),
                new PointF(cx + 3.8f, cy + 6f),
                new PointF(cx + 4.5f, cy - 4f)
            });
            // Inner ribs
            g.DrawLine(p, cx - 1.6f, cy - 1.2f, cx - 1.6f, cy + 3.6f);
            g.DrawLine(p, cx + 1.6f, cy - 1.2f, cx + 1.6f, cy + 3.6f);
        }
        g.SmoothingMode = prev;
    }

    static void FillRoundedRect(Graphics g, RectangleF r, float radius, Color color)
    {
        float d = radius * 2f;
        using (GraphicsPath path = new GraphicsPath())
        {
            path.AddArc(r.X, r.Y, d, d, 180, 90);
            path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            SmoothingMode prev = g.SmoothingMode;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (SolidBrush b = new SolidBrush(color))
                g.FillPath(b, path);
            g.SmoothingMode = prev;
        }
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

        ClampScroll();
        double now = NowSeconds();
        if (copiedAccount != null && now >= copiedUntil)
        {
            copiedAccount = null;
            copiedUntil = 0.0;
        }
        bool darkBg = Pal.Bg.GetBrightness() < 0.5f;
        int trashBaseX = RowW - IconRightMargin - DeleteIconSize;
        for (int i = 0; i < Items.Count; i++)
        {
            Account a = Items[i];
            int y = i * RowH - scrollOffset;
            if (y + RowH <= 0 || y >= Height) continue;
            bool isCopied = copiedAccount != null && object.ReferenceEquals(a, copiedAccount) && now < copiedUntil;
            float rawR = 0f;
            reveal.TryGetValue(a, out rawR);
            float r = EaseOutCubic(rawR);
            bool isHoveredRow = hoveredAccount != null && object.ReferenceEquals(a, hoveredAccount);

            Color bg = (i == Selected) ? Pal.Sel : ((i % 2 == 0) ? Pal.Bg : Pal.RowAlt);
            using (SolidBrush b = new SolidBrush(bg)) g.FillRectangle(b, 0, y, RowW, RowH);

            int nameRightPad = 30 + (isCopied ? 26 : 0) + (int)Math.Round(26f * r);
            TextRenderer.DrawText(g, a.Name, Fonts.Name, new Rectangle(16, y + 6, RowW - nameRightPad, 22), Pal.Name,
                LeftFlags | TextFormatFlags.EndEllipsis);
            TextRenderer.DrawText(g, a.Hmac == null ? "invalid key" : Group(a.Code), Fonts.Code,
                new Rectangle(14, y + 25, 190, 32), Pal.Text, LeftFlags);

            if (isCopied)
            {
                Bitmap icon = GetCopiedIcon(darkBg);
                float clipX = trashBaseX - (DeleteIconSize + IconGap) * r;
                float clipY = y + (RowH - CopiedIconSize) / 2f;
                if (r <= 0.001f || r >= 0.999f)
                    g.DrawImageUnscaled(icon, (int)Math.Round(clipX), (int)Math.Round(clipY));
                else
                    g.DrawImage(icon, clipX, clipY, CopiedIconSize, CopiedIconSize);
            }

            if (r > 0.01f)
            {
                float trashX = trashBaseX + (1f - r) * 6f;
                float trashY = y + (RowH - DeleteIconSize) / 2f;
                int alpha = Math.Max(0, Math.Min(255, (int)Math.Round(255f * r)));
                if (isHoveredRow && hoverOnDelete)
                {
                    RectangleF pill = new RectangleF(trashX - 4f, trashY - 4f, DeleteIconSize + 8f, DeleteIconSize + 8f);
                    FillRoundedRect(g, pill, 4f, Color.FromArgb((int)Math.Round(36f * r), Pal.Red));
                }
                Color iconCol = Color.FromArgb(alpha, (isHoveredRow && hoverOnDelete) ? Pal.Red : Pal.Muted);
                DrawTrashIcon(g, trashX, trashY, DeleteIconSize, iconCol);
            }

            if (i < Items.Count - 1)
            {
                using (Pen sep = new Pen(Pal.Border))
                    g.DrawLine(sep, 0, y + RowH - 1, RowW, y + RowH - 1);
            }
        }

        int totalH = Items.Count * RowH;
        if (totalH > Height && Height > 0)
        {
            int thumbH = Math.Max(18, Height * Height / totalH);
            int maxOff = totalH - Height;
            int thumbY = (maxOff > 0) ? scrollOffset * (Height - thumbH) / maxOff : 0;
            using (SolidBrush sb = new SolidBrush(Pal.Border))
                g.FillRectangle(sb, RowW - 3, thumbY, 3, thumbH);
        }
    }
}

// Double-buffered footer panel that paints the seamless 3px horizontal countdown bar,
// firework sparkles at its moving tip, and the bold centered seconds counter right below it.
class CountdownFooterPanel : Panel
{
    const int StripH = 38;

    struct Spark
    {
        public float X, Y, Vx, Vy, Life, MaxLife, Size;
        public Color Color;
        public bool Star;
    }

    public Palette Pal = Palette.Light;
    public bool ShowCountdown;

    readonly List<Spark> sparks = new List<Spark>();
    readonly Random rng = new Random();
    int lastTickMs = Environment.TickCount;
    int lastSecond = -1;

    public CountdownFooterPanel()
    {
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                 ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
    }

    public void ResetAnimation()
    {
        lastTickMs = Environment.TickCount;
        lastSecond = -1;
        sparks.Clear();
        Invalidate(new Rectangle(0, 0, Width, Math.Min(Height, StripH)));
    }

    void EmitBurst(float cx, float cy, int count, Color accent, float speedScale)
    {
        Color[] palette = new Color[]
        {
            Color.White,
            Color.FromArgb(255, 232, 120),
            Color.FromArgb(255, 168, 55),
            accent
        };
        for (int i = 0; i < count; i++)
        {
            // Spray mostly downward/left-right so sparkles shine cleanly above and around the timer
            double ang = (rng.NextDouble() * Math.PI * 0.9) + (Math.PI * 0.05);
            float spd = (18f + (float)rng.NextDouble() * 44f) * speedScale;
            Spark sp = new Spark();
            sp.X = cx + ((float)rng.NextDouble() - 0.5f) * 3f;
            sp.Y = cy + (float)rng.NextDouble() * 2.5f;
            sp.Vx = (float)Math.Cos(ang) * spd * 0.75f;
            sp.Vy = (float)Math.Sin(ang) * spd * 0.55f;
            sp.MaxLife = 0.28f + (float)rng.NextDouble() * 0.42f;
            sp.Life = sp.MaxLife;
            sp.Size = 1.4f + (float)rng.NextDouble() * 1.8f;
            sp.Color = palette[rng.Next(palette.Length)];
            sp.Star = rng.Next(3) == 0;
            sparks.Add(sp);
        }
        if (sparks.Count > 56) sparks.RemoveRange(0, sparks.Count - 56);
    }

    public void TickAnimation()
    {
        if (!ShowCountdown || Width <= 0) return;
        int now = Environment.TickCount;
        float dt = unchecked(now - lastTickMs) / 1000f;
        lastTickMs = now;
        if (dt <= 0f || dt > 0.2f) dt = 0.045f;

        double left = 30.0 - (CodeList.NowSeconds() % 30.0);
        int secs = Math.Max(1, Math.Min(30, (int)Math.Ceiling(left)));
        Color accent = left <= 5.0 ? Pal.Red : Pal.Blue;
        float tipX = (float)(Width * left / 30.0);

        for (int i = sparks.Count - 1; i >= 0; i--)
        {
            Spark sp = sparks[i];
            sp.Life -= dt;
            if (sp.Life <= 0f || sp.Y > StripH) { sparks.RemoveAt(i); continue; }
            sp.Vy += 48f * dt;
            sp.X += sp.Vx * dt;
            sp.Y += sp.Vy * dt;
            sparks[i] = sp;
        }

        if (rng.Next(100) < 70)
            EmitBurst(tipX, 1.5f, 1, accent, 0.6f);

        if (secs != lastSecond)
        {
            int burst = (secs == 30) ? 12 : (secs <= 5 ? 8 : 4);
            EmitBurst(tipX, 1.5f, burst, accent, secs == 30 ? 1.1f : 0.85f);
            lastSecond = secs;
        }

        Invalidate(new Rectangle(0, 0, Width, Math.Min(Height, StripH)));
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        using (SolidBrush bg = new SolidBrush(BackColor))
            g.FillRectangle(bg, ClientRectangle);

        using (Pen p = new Pen(Pal.Border))
            g.DrawLine(p, 0, 0, Width, 0);

        if (!ShowCountdown) return;

        double left = 30.0 - (CodeList.NowSeconds() % 30.0);
        int secs = Math.Max(1, Math.Min(30, (int)Math.Ceiling(left)));
        Color accent = left <= 5.0 ? Pal.Red : Pal.Blue;

        // Horizontal 3px countdown bar directly above the seconds counter
        float barW = (float)(Width * left / 30.0);
        if (barW >= 1f)
        {
            using (SolidBrush bar = new SolidBrush(accent))
                g.FillRectangle(bar, 0, 0, barW, 3f);
        }

        // Centered bold seconds counter
        TextRenderer.DrawText(g, secs + "s", Fonts.Timer,
            new Rectangle(0, 5, Width, 24), accent,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter |
            TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine);

        // Firework sparkles at the moving tip, clipped cleanly to the countdown header strip
        GraphicsState gs = g.Save();
        g.SetClip(new Rectangle(0, 0, Width, Math.Min(Height, StripH)));
        g.SmoothingMode = SmoothingMode.AntiAlias;
        for (int i = 0; i < sparks.Count; i++)
        {
            Spark sp = sparks[i];
            float frac = Math.Max(0f, Math.Min(1f, sp.Life / sp.MaxLife));
            int alpha = (int)(frac * 255);
            Color c = Color.FromArgb(alpha, sp.Color);
            if (sp.Star)
            {
                float r = sp.Size * (0.7f + 0.6f * frac);
                using (Pen p = new Pen(c, 1.3f))
                {
                    g.DrawLine(p, sp.X - r, sp.Y, sp.X + r, sp.Y);
                    g.DrawLine(p, sp.X, sp.Y - r, sp.X, sp.Y + r);
                }
            }
            else
            {
                float d = sp.Size * (0.5f + 0.7f * frac);
                using (SolidBrush b = new SolidBrush(c))
                    g.FillEllipse(b, sp.X - d / 2f, sp.Y - d / 2f, d, d);
            }
        }
        g.Restore(gs);
    }
}

// ---------------------------------------------------------------- Win32 focus + global hotkey

static class Win32
{
    public const int WM_HOTKEY = 0x0312;
    public const int WM_APP_HOTKEY = 0x8001;
    public const int WH_KEYBOARD_LL = 13;
    public const int WH_MOUSE_LL = 14;
    public const int WM_KEYDOWN = 0x0100;
    public const int WM_KEYUP = 0x0101;
    public const int WM_SYSKEYDOWN = 0x0104;
    public const int WM_SYSKEYUP = 0x0105;
    public const int WM_LBUTTONDOWN = 0x0201;
    public const int WM_RBUTTONDOWN = 0x0204;
    public const int WM_MBUTTONDOWN = 0x0207;
    public const int WM_XBUTTONDOWN = 0x020B;
    public const uint LLKHF_INJECTED = 0x10;
    public const uint KEYEVENTF_KEYUP = 0x0002;
    public const uint MOD_ALT = 0x0001;
    public const uint MOD_CONTROL = 0x0002;
    public const uint MOD_SHIFT = 0x0004;
    public const uint MOD_WIN = 0x0008;
    public const uint MOD_NOREPEAT = 0x4000;

    public const int VK_SHIFT = 0x10;
    public const int VK_CONTROL = 0x11;
    public const int VK_MENU = 0x12;
    public const int VK_LWIN = 0x5B;
    public const int VK_RWIN = 0x5C;
    public const int VK_MASK = 0xE8;

    public delegate IntPtr LowLevelKeyboardProc(int nCode, IntPtr wParam, IntPtr lParam);
    public delegate IntPtr LowLevelMouseProc(int nCode, IntPtr wParam, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential)]
    public struct POINT
    {
        public int x;
        public int y;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct MSLLHOOKSTRUCT
    {
        public POINT pt;
        public uint mouseData;
        public uint flags;
        public uint time;
        public IntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct KBDLLHOOKSTRUCT
    {
        public uint vkCode;
        public uint scanCode;
        public uint flags;
        public uint time;
        public IntPtr dwExtraInfo;
    }

    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool IsWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);

    [DllImport("kernel32.dll")]
    public static extern uint GetCurrentThreadId();

    [DllImport("user32.dll")]
    public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);

    [DllImport("user32.dll")]
    public static extern bool BringWindowToTop(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

    [DllImport("user32.dll")]
    public static extern bool UnregisterHotKey(IntPtr hWnd, int id);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern IntPtr SetWindowsHookEx(int idHook, LowLevelKeyboardProc lpfn, IntPtr hMod, uint dwThreadId);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern IntPtr SetWindowsHookEx(int idHook, LowLevelMouseProc lpfn, IntPtr hMod, uint dwThreadId);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool UnhookWindowsHookEx(IntPtr hhk);

    [DllImport("user32.dll")]
    public static extern IntPtr CallNextHookEx(IntPtr hhk, int nCode, IntPtr wParam, IntPtr lParam);

    [DllImport("kernel32.dll", CharSet = CharSet.Auto)]
    public static extern IntPtr GetModuleHandle(string lpModuleName);

    [DllImport("user32.dll")]
    public static extern short GetAsyncKeyState(int vKey);

    [DllImport("user32.dll")]
    public static extern bool PostMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool DestroyIcon(IntPtr hIcon);

    [DllImport("user32.dll")]
    public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);

    public static bool IsDown(int vk) { return (GetAsyncKeyState(vk) & 0x8000) != 0; }

    public static void GetModifiers(out bool win, out bool ctrl, out bool alt, out bool shift)
    {
        win = IsDown(VK_LWIN) || IsDown(VK_RWIN);
        ctrl = IsDown(VK_CONTROL);
        alt = IsDown(VK_MENU);
        shift = IsDown(VK_SHIFT);
    }

    public static void MaskWinKey()
    {
        keybd_event(VK_MASK, 0, 0, UIntPtr.Zero);
        keybd_event(VK_MASK, 0, KEYEVENTF_KEYUP, UIntPtr.Zero);
    }

    public static void ForceForeground(IntPtr hWnd)
    {
        if (hWnd == IntPtr.Zero || !IsWindow(hWnd)) return;
        IntPtr fg = GetForegroundWindow();
        if (fg == hWnd) return;

        uint dummy;
        uint fgThread = fg != IntPtr.Zero ? GetWindowThreadProcessId(fg, out dummy) : 0;
        uint curThread = GetCurrentThreadId();
        bool attached = false;
        if (fgThread != 0 && fgThread != curThread)
            attached = AttachThreadInput(curThread, fgThread, true);
        try
        {
            BringWindowToTop(hWnd);
            SetForegroundWindow(hWnd);
        }
        finally
        {
            if (attached) AttachThreadInput(curThread, fgThread, false);
        }
    }
}

class ShortcutSpec
{
    public bool Win;
    public bool Ctrl;
    public bool Alt;
    public bool Shift;
    public Keys Key;

    public bool IsDisabled { get { return Key == Keys.None; } }

    public bool IsValid
    {
        get
        {
            if (Key == Keys.None) return false;
            if (Win || Ctrl || Alt || Shift) return true;
            return Key >= Keys.F1 && Key <= Keys.F24;
        }
    }

    public static bool IsModifierKey(Keys k)
    {
        return k == Keys.LWin || k == Keys.RWin ||
               k == Keys.ControlKey || k == Keys.LControlKey || k == Keys.RControlKey ||
               k == Keys.Menu || k == Keys.LMenu || k == Keys.RMenu ||
               k == Keys.ShiftKey || k == Keys.LShiftKey || k == Keys.RShiftKey;
    }

    public static ShortcutSpec Parse(string text)
    {
        ShortcutSpec s = new ShortcutSpec();
        if (string.IsNullOrWhiteSpace(text)) return s;
        foreach (string raw in text.Split('+'))
        {
            string p = raw.Trim();
            if (p.Length == 0) continue;
            string up = p.ToUpperInvariant();
            if (up == "WIN" || up == "WINDOWS" || up == "SUPER" || up == "META") s.Win = true;
            else if (up == "CTRL" || up == "CONTROL") s.Ctrl = true;
            else if (up == "ALT") s.Alt = true;
            else if (up == "SHIFT") s.Shift = true;
            else if (p.Length == 1 && p[0] >= '0' && p[0] <= '9') s.Key = Keys.D0 + (p[0] - '0');
            else
            {
                try
                {
                    Keys parsed = (Keys)Enum.Parse(typeof(Keys), p, true);
                    if (!IsModifierKey(parsed)) s.Key = parsed;
                }
                catch (ArgumentException) { }
            }
        }
        return s;
    }

    public uint Win32Modifiers()
    {
        uint m = Win32.MOD_NOREPEAT;
        if (Win) m |= Win32.MOD_WIN;
        if (Ctrl) m |= Win32.MOD_CONTROL;
        if (Alt) m |= Win32.MOD_ALT;
        if (Shift) m |= Win32.MOD_SHIFT;
        return m;
    }

    public static string KeyLabel(Keys k)
    {
        if (k >= Keys.D0 && k <= Keys.D9) return ((char)('0' + (k - Keys.D0))).ToString();
        if (k == Keys.Oemtilde) return "`";
        if (k == Keys.OemMinus) return "-";
        if (k == Keys.Oemplus) return "=";
        if (k == Keys.OemOpenBrackets) return "[";
        if (k == Keys.OemCloseBrackets) return "]";
        if (k == Keys.OemPipe) return "\\";
        if (k == Keys.OemSemicolon) return ";";
        if (k == Keys.OemQuotes) return "'";
        if (k == Keys.Oemcomma) return ",";
        if (k == Keys.OemPeriod) return ".";
        if (k == Keys.OemQuestion) return "/";
        return k.ToString();
    }

    public override string ToString()
    {
        if (!IsValid) return "";
        List<string> parts = new List<string>();
        if (Win) parts.Add("Win");
        if (Ctrl) parts.Add("Ctrl");
        if (Alt) parts.Add("Alt");
        if (Shift) parts.Add("Shift");
        parts.Add(KeyLabel(Key));
        return string.Join("+", parts.ToArray());
    }
}

enum HotKeyMode { Disabled, Registered, Hook }

class HotKeyManager : IDisposable
{
    const int HotKeyId = 0x544F;
    readonly IntPtr targetHwnd;
    readonly Win32.LowLevelKeyboardProc hookProc;
    IntPtr hookHandle = IntPtr.Zero;
    ShortcutSpec current = new ShortcutSpec();
    bool registered;
    bool paused;
    uint suppressedVk;

    public HotKeyMode Mode { get; private set; }
    public ShortcutSpec Current { get { return current; } }

    public HotKeyManager(IntPtr targetHwnd)
    {
        this.targetHwnd = targetHwnd;
        this.hookProc = HookCallback;
        Mode = HotKeyMode.Disabled;
    }

    public void Pause() { paused = true; suppressedVk = 0; }
    public void Resume() { paused = false; suppressedVk = 0; }

    public void Apply(ShortcutSpec spec)
    {
        Clear();
        current = spec ?? new ShortcutSpec();
        if (!current.IsValid)
        {
            Mode = HotKeyMode.Disabled;
            return;
        }

        // Prefer RegisterHotKey (zero overhead). Fall back to WH_KEYBOARD_LL if Windows reserves it (e.g. Win+T).
        if (Win32.RegisterHotKey(targetHwnd, HotKeyId, current.Win32Modifiers(), (uint)current.Key))
        {
            registered = true;
            Mode = HotKeyMode.Registered;
            return;
        }

        IntPtr hMod = Win32.GetModuleHandle(null);
        hookHandle = Win32.SetWindowsHookEx(Win32.WH_KEYBOARD_LL, hookProc, hMod, 0);
        if (hookHandle != IntPtr.Zero)
            Mode = HotKeyMode.Hook;
        else
            Mode = HotKeyMode.Disabled;
    }

    public void Clear()
    {
        if (registered)
        {
            Win32.UnregisterHotKey(targetHwnd, HotKeyId);
            registered = false;
        }
        if (hookHandle != IntPtr.Zero)
        {
            Win32.UnhookWindowsHookEx(hookHandle);
            hookHandle = IntPtr.Zero;
        }
        suppressedVk = 0;
        Mode = HotKeyMode.Disabled;
    }

    IntPtr HookCallback(int nCode, IntPtr wParam, IntPtr lParam)
    {
        if (nCode >= 0 && !paused && current.IsValid)
        {
            int msg = wParam.ToInt32();
            Win32.KBDLLHOOKSTRUCT kb = (Win32.KBDLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(Win32.KBDLLHOOKSTRUCT));
            if ((kb.flags & Win32.LLKHF_INJECTED) == 0)
            {
                bool isDown = (msg == Win32.WM_KEYDOWN || msg == Win32.WM_SYSKEYDOWN);
                bool isUp = (msg == Win32.WM_KEYUP || msg == Win32.WM_SYSKEYUP);
                if (isUp && suppressedVk != 0 && kb.vkCode == suppressedVk)
                {
                    suppressedVk = 0;
                    return (IntPtr)1;
                }
                if (isDown && kb.vkCode == (uint)current.Key)
                {
                    if (suppressedVk == kb.vkCode) return (IntPtr)1; // ignore key repeat
                    bool w, c, a, s;
                    Win32.GetModifiers(out w, out c, out a, out s);
                    if (w == current.Win && c == current.Ctrl && a == current.Alt && s == current.Shift)
                    {
                        suppressedVk = kb.vkCode;
                        if (current.Win) Win32.MaskWinKey();
                        Win32.PostMessage(targetHwnd, Win32.WM_APP_HOTKEY, IntPtr.Zero, IntPtr.Zero);
                        return (IntPtr)1;
                    }
                }
            }
        }
        return Win32.CallNextHookEx(hookHandle, nCode, wParam, lParam);
    }

    public void Dispose() { Clear(); }
}

// ---------------------------------------------------------------- clipboard privacy helper

static class SafeClipboard
{
    static readonly System.Windows.Forms.Timer ClearTimer = new System.Windows.Forms.Timer();
    static string lastSensitive;
    static bool hookInstalled;

    public static void SetSensitive(string text, int clearAfterSeconds)
    {
        if (string.IsNullOrEmpty(text)) return;
        try
        {
            DataObject data = new DataObject();
            data.SetData(DataFormats.UnicodeText, true, text);
            data.SetData(DataFormats.Text, true, text);
            // Exclude from Windows 10/11 Clipboard History (Win+V), Cloud Clipboard Sync, and monitors.
            data.SetData("ExcludeClipboardContentFromMonitorProcessing", false, new MemoryStream(new byte[] { 0, 0, 0, 0 }));
            data.SetData("CanIncludeInClipboardHistory", false, BitConverter.GetBytes(0));
            data.SetData("CanUploadToCloudClipboard", false, BitConverter.GetBytes(0));
            Clipboard.SetDataObject(data, true);
        }
        catch (ExternalException)
        {
            try { Clipboard.SetText(text); } catch (ExternalException) { }
        }

        lastSensitive = text;
        if (!hookInstalled)
        {
            hookInstalled = true;
            ClearTimer.Tick += delegate
            {
                ClearTimer.Stop();
                ClearIfStillMatching();
            };
        }
        ClearTimer.Stop();
        if (clearAfterSeconds > 0)
        {
            ClearTimer.Interval = clearAfterSeconds * 1000;
            ClearTimer.Start();
        }
    }

    static void ClearIfStillMatching()
    {
        string expected = lastSensitive;
        lastSensitive = null;
        if (string.IsNullOrEmpty(expected)) return;
        try
        {
            if (Clipboard.ContainsText() && string.Equals(Clipboard.GetText(), expected, StringComparison.Ordinal))
                Clipboard.Clear();
        }
        catch (ExternalException) { }
    }
}

// ---------------------------------------------------------------- the popup window

class PopupForm : Form
{
    const int HeaderH = 36;
    const int FooterH = 84;
    const int EmptyH = 70;
    const int EM_SETCUEBANNER = 0x1501;
    const int WS_EX_TOOLWINDOW = 0x80;

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, string lParam);

    readonly List<Account> accounts;
    readonly Panel header = new Panel();
    readonly CodeList list = new CodeList();
    readonly CountdownFooterPanel footer = new CountdownFooterPanel();
    readonly Label status = new Label();
    readonly TextBox tbName = new TextBox();
    readonly TextBox tbKey = new TextBox();
    readonly Button btnAdd = new Button();
    readonly Button btnUndo = new Button();
    readonly Button btnQrScan = new Button();
    readonly Button btnImport = new Button();
    readonly Button btnExport = new Button();
    readonly Button btnUpdate = new Button();
    readonly ContextMenuStrip rowMenu = new ContextMenuStrip();
    readonly ToolTip tip = new ToolTip();
    readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
    readonly Win32.LowLevelMouseProc mouseProc;
    IntPtr mouseHook = IntPtr.Zero;
    const double TypeAheadTimeoutMs = 1000.0;
    const double UndoDurationSec = 10.0;
    const double RestoredDurationSec = 3.0;
    const double RestoredFadeSec = 0.8;
    const int UndoBtnW = 56;
    const int UndoBtnH = 24;
    const int UndoGap = 6;
    Palette pal = Palette.Light;
    IntPtr prevForeground = IntPtr.Zero;
    bool hasUpdate;
    bool contextMenuOpen;
    bool showingUndoStatus;
    bool showingRestoredStatus;
    Account contextMenuAccount;
    Account pendingUndoAccount;
    int pendingUndoIndex = -1;
    double pendingUndoUntil;
    double restoredStatusUntil;
    const double HeightAnimSec = 0.22;
    Color lastUndoBack = Color.Empty;
    Color lastUndoFore = Color.Empty;
    bool heightAnimating;
    double heightAnimStart;
    int heightAnimFrom;
    int heightAnimTo;
    string typeAhead = "";
    DateTime typeAheadTime = DateTime.MinValue;

    public DateTime LastHideUtc = DateTime.MinValue;
    public event Action ImportRequested;
    public event Action<string> AccountCopied;
    public event Action ExportRequested;
    public event Action CameraScanRequested;
    public event Action UpdateRequested;
    public event Action HotKeyPressed;

    public PopupForm(List<Account> accounts)
    {
        this.accounts = accounts;
        this.mouseProc = MouseHookCallback;

        Text = "TOTP Codes Tray";
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        ShowIcon = false;
        TopMost = true;
        StartPosition = FormStartPosition.Manual;

        header.TabIndex = 0;
        header.TabStop = false;
        Controls.Add(header);

        btnUpdate.Text = "Update";
        btnUpdate.Font = Fonts.Small;
        btnUpdate.FlatStyle = FlatStyle.Flat;
        btnUpdate.FlatAppearance.BorderSize = 0;
        btnUpdate.ForeColor = Color.White;
        btnUpdate.Cursor = Cursors.Hand;
        btnUpdate.TabStop = true;
        btnUpdate.TabIndex = 0;
        btnUpdate.Visible = false;
        btnUpdate.Paint += PaintFocusRing;
        btnUpdate.GotFocus += delegate { btnUpdate.Invalidate(); };
        btnUpdate.LostFocus += delegate { btnUpdate.Invalidate(); };
        btnUpdate.Click += delegate { HidePopup(false); if (UpdateRequested != null) UpdateRequested(); };
        header.Controls.Add(btnUpdate);
        tip.SetToolTip(btnUpdate, "Install available update...");

        btnImport.Text = "";
        btnImport.FlatStyle = FlatStyle.Flat;
        btnImport.FlatAppearance.BorderSize = 0;
        btnImport.Cursor = Cursors.Hand;
        btnImport.TabStop = true;
        btnImport.TabIndex = 1;
        btnImport.Paint += PaintImportButton;
        btnImport.GotFocus += delegate { btnImport.Invalidate(); };
        btnImport.LostFocus += delegate { btnImport.Invalidate(); };
        btnImport.Click += delegate { HidePopup(false); if (ImportRequested != null) ImportRequested(); };
        header.Controls.Add(btnImport);
        tip.SetToolTip(btnImport, "Import accounts (URL or QR code)...");

        btnExport.Text = "";
        btnExport.FlatStyle = FlatStyle.Flat;
        btnExport.FlatAppearance.BorderSize = 0;
        btnExport.Cursor = Cursors.Hand;
        btnExport.TabStop = true;
        btnExport.TabIndex = 2;
        btnExport.Paint += PaintExportButton;
        btnExport.GotFocus += delegate { btnExport.Invalidate(); };
        btnExport.LostFocus += delegate { btnExport.Invalidate(); };
        btnExport.Click += delegate { HidePopup(false); if (ExportRequested != null) ExportRequested(); };
        header.Controls.Add(btnExport);
        tip.SetToolTip(btnExport, "Export accounts...");

        rowMenu.Items.Add("Delete", null, delegate
        {
            Account target = contextMenuAccount;
            contextMenuAccount = null;
            if (target != null) DeleteAccount(target);
        });
        rowMenu.Opening += delegate { contextMenuOpen = true; };
        rowMenu.Closed += delegate
        {
            // Delay clearing so ToolStripItem.Click (which fires after Closed) still sees contextMenuAccount.
            try
            {
                BeginInvoke(new MethodInvoker(delegate { contextMenuOpen = false; }));
            }
            catch (InvalidOperationException)
            {
                contextMenuOpen = false;
            }
        };

        list.Items = accounts;
        list.RowActivated += delegate(Account a) { CopyAndClose(a); };
        list.DeleteRequested += DeleteAccount;
        list.RowContextMenuRequested += ShowRowContextMenu;
        list.KeyCharTyped += HandleTypeAheadChar;
        list.UserClicked += ResetTypeAhead;
        list.TabIndex = 1;
        Controls.Add(list);

        footer.TabIndex = 2;
        footer.TabStop = false;
        Controls.Add(footer);

        status.AutoSize = false;
        status.AutoEllipsis = true;
        status.Font = Fonts.Small;
        status.SetBounds(10, 10, CodeList.RowW - 48, 20);
        footer.Controls.Add(status);

        btnQrScan.Text = "";
        btnQrScan.FlatStyle = FlatStyle.Flat;
        btnQrScan.FlatAppearance.BorderSize = 0;
        btnQrScan.Cursor = Cursors.Hand;
        btnQrScan.TabStop = true;
        btnQrScan.TabIndex = 0;
        btnQrScan.SetBounds(CodeList.RowW - 36, 6, 26, 26);
        btnQrScan.Paint += PaintQrScanIcon;
        btnQrScan.GotFocus += delegate { btnQrScan.Invalidate(); };
        btnQrScan.LostFocus += delegate { btnQrScan.Invalidate(); };
        btnQrScan.Click += delegate { HidePopup(false); if (CameraScanRequested != null) CameraScanRequested(); };
        footer.Controls.Add(btnQrScan);
        tip.SetToolTip(btnQrScan, "Scan QR code with camera");

        btnUndo.Text = "Undo";
        btnUndo.Font = Fonts.Small;
        btnUndo.FlatStyle = FlatStyle.Flat;
        btnUndo.FlatAppearance.BorderSize = 0;
        btnUndo.ForeColor = Color.White;
        btnUndo.Padding = Padding.Empty;
        btnUndo.Margin = Padding.Empty;
        btnUndo.TextAlign = ContentAlignment.MiddleCenter;
        btnUndo.UseCompatibleTextRendering = false;
        btnUndo.Cursor = Cursors.Hand;
        btnUndo.TabStop = true;
        btnUndo.TabIndex = 1;
        btnUndo.Visible = false;
        btnUndo.Paint += PaintFocusRing;
        btnUndo.GotFocus += delegate { btnUndo.Invalidate(); };
        btnUndo.LostFocus += delegate { btnUndo.Invalidate(); };
        btnUndo.Click += delegate { UndoDelete(); };
        footer.Controls.Add(btnUndo);
        tip.SetToolTip(btnUndo, "Restore deleted account");

        ConfigureInput(tbName, "Name", 10, 88, 2);
        ConfigureInput(tbKey, "Key", 104, 110, 3);

        btnAdd.Text = "Add";
        btnAdd.Font = Fonts.Name;
        btnAdd.FlatStyle = FlatStyle.Flat;
        btnAdd.FlatAppearance.BorderSize = 0;
        btnAdd.ForeColor = Color.White;
        btnAdd.Cursor = Cursors.Hand;
        btnAdd.TabStop = true;
        btnAdd.TabIndex = 4;
        btnAdd.SetBounds(220, 39, 48, tbName.Height + 2);
        btnAdd.Paint += PaintFocusRing;
        btnAdd.GotFocus += delegate { btnAdd.Invalidate(); };
        btnAdd.LostFocus += delegate { btnAdd.Invalidate(); };
        btnAdd.Click += delegate { AddAccount(); };
        footer.Controls.Add(btnAdd);

        timer.Interval = 45;                // ~22 fps only while popup is open (smooth countdown bar & sparkles)
        timer.Tick += delegate
        {
            UpdateCodes();
            list.CheckCopyExpired();
            list.TickAnimation();
            CheckUndoExpired();
            TickUndoAnimation();
            TickRestoredStatus();
            TickHeightAnimation();
            footer.TickAnimation();
        };

        Deactivate += delegate { if (!contextMenuOpen && Visible) HidePopup(false); };

        Account savedUndoAcc;
        int savedUndoIdx;
        double savedUndoExp;
        if (Store.LoadUndo(out savedUndoAcc, out savedUndoIdx, out savedUndoExp) &&
            !Store.Has(accounts, savedUndoAcc.Name))
        {
            pendingUndoAccount = savedUndoAcc;
            pendingUndoIndex = savedUndoIdx;
            pendingUndoUntil = savedUndoExp;
        }
        else if (savedUndoAcc != null)
        {
            Store.ClearUndo();
        }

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

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == Win32.WM_HOTKEY || m.Msg == Win32.WM_APP_HOTKEY)
        {
            if (HotKeyPressed != null) HotKeyPressed();
            return;
        }
        base.WndProc(ref m);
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
        btnImport.BackColor = pal.RowAlt;
        btnImport.FlatAppearance.MouseOverBackColor = pal.Sel;
        btnImport.FlatAppearance.MouseDownBackColor = pal.Sel;
        btnImport.ForeColor = pal.Blue;
        btnImport.Invalidate();
        btnExport.BackColor = pal.RowAlt;
        btnExport.FlatAppearance.MouseOverBackColor = pal.Sel;
        btnExport.FlatAppearance.MouseDownBackColor = pal.Sel;
        btnExport.ForeColor = pal.Blue;
        btnExport.Invalidate();
        btnQrScan.BackColor = pal.RowAlt;
        btnQrScan.FlatAppearance.MouseOverBackColor = pal.Sel;
        btnQrScan.FlatAppearance.MouseDownBackColor = pal.Sel;
        btnQrScan.ForeColor = pal.Blue;
        btnQrScan.Invalidate();
        lastUndoBack = Color.Empty;
        lastUndoFore = Color.Empty;
        ApplyUndoFade();
        header.BackColor = pal.RowAlt;
        btnUpdate.BackColor = pal.Blue;
        btnUpdate.ForeColor = Color.White;
        btnUpdate.Invalidate();
        list.Pal = pal;
        footer.Pal = pal;
        if (showingUndoStatus && pendingUndoAccount != null)
            SetStatus("Deleted " + pendingUndoAccount.Name, true, false);
        else if (showingRestoredStatus)
            TickRestoredStatus();
        else
            SetStatus("Add account", false, false);
        footer.Invalidate();
        list.Invalidate();
    }

    static readonly TextFormatFlags HeaderBtnFlags = TextFormatFlags.Left | TextFormatFlags.VerticalCenter |
        TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine;

    void PaintFocusRing(object sender, PaintEventArgs e)
    {
        Control c = sender as Control;
        if (c == null || !c.Focused) return;
        Color ring = (c == btnUpdate || c == btnAdd || c == btnUndo) ? Color.White : pal.Blue;
        using (Pen p = new Pen(ring, 1.5f))
        {
            p.DashStyle = DashStyle.Dot;
            e.Graphics.DrawRectangle(p, 1, 1, c.Width - 3, c.Height - 3);
        }
    }

    void PaintImportButton(object sender, PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        int cx = 14;
        int cy = btnImport.Height / 2;
        using (Pen p = new Pen(pal.Blue, 1.5f))
        {
            p.StartCap = LineCap.Round;
            p.EndCap = LineCap.Round;
            p.LineJoin = LineJoin.Round;
            // Downward arrow
            g.DrawLine(p, cx, cy - 5, cx, cy + 2);
            g.DrawLines(p, new Point[] {
                new Point(cx - 3, cy - 1),
                new Point(cx, cy + 2),
                new Point(cx + 3, cy - 1)
            });
            // Tray bracket
            g.DrawLines(p, new Point[] {
                new Point(cx - 5, cy + 2),
                new Point(cx - 5, cy + 5),
                new Point(cx + 5, cy + 5),
                new Point(cx + 5, cy + 2)
            });
        }
        TextRenderer.DrawText(g, "Import", Fonts.Small,
            new Rectangle(25, 0, btnImport.Width - 27, btnImport.Height), pal.Blue, HeaderBtnFlags);
        PaintFocusRing(sender, e);
    }

    // Export icon: crisp 45-degree up-right pointing arrow emerging from an open box
    void PaintExportButton(object sender, PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        int cx = 14;
        int cy = btnExport.Height / 2;
        using (Pen p = new Pen(pal.Blue, 1.5f))
        {
            p.StartCap = LineCap.Round;
            p.EndCap = LineCap.Round;
            p.LineJoin = LineJoin.Round;
            // Open box (top-right corner open)
            g.DrawLines(p, new Point[] {
                new Point(cx - 1, cy - 4),
                new Point(cx - 5, cy - 4),
                new Point(cx - 5, cy + 5),
                new Point(cx + 4, cy + 5),
                new Point(cx + 4, cy + 1)
            });
            // 45-degree arrow pointing up-right
            g.DrawLine(p, cx - 1, cy + 1, cx + 5, cy - 5);
            g.DrawLines(p, new Point[] {
                new Point(cx + 1, cy - 5),
                new Point(cx + 5, cy - 5),
                new Point(cx + 5, cy - 1)
            });
        }
        TextRenderer.DrawText(g, "Export", Fonts.Small,
            new Rectangle(25, 0, btnExport.Width - 27, btnExport.Height), pal.Blue, HeaderBtnFlags);
        PaintFocusRing(sender, e);
    }

    // Quick QR camera scan icon: viewfinder corner brackets with miniature QR finder squares
    void PaintQrScanIcon(object sender, PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        int cx = btnQrScan.Width / 2;
        int cy = btnQrScan.Height / 2;
        using (Pen p = new Pen(pal.Blue, 1.6f))
        {
            p.StartCap = LineCap.Round;
            p.EndCap = LineCap.Round;
            p.LineJoin = LineJoin.Round;
            int o = 8;
            int arm = 4;
            // Top-left bracket
            g.DrawLines(p, new Point[] { new Point(cx - o, cy - o + arm), new Point(cx - o, cy - o), new Point(cx - o + arm, cy - o) });
            // Top-right bracket
            g.DrawLines(p, new Point[] { new Point(cx + o - arm, cy - o), new Point(cx + o, cy - o), new Point(cx + o, cy - o + arm) });
            // Bottom-left bracket
            g.DrawLines(p, new Point[] { new Point(cx - o, cy + o - arm), new Point(cx - o, cy + o), new Point(cx - o + arm, cy + o) });
            // Bottom-right bracket
            g.DrawLines(p, new Point[] { new Point(cx + o - arm, cy + o), new Point(cx + o, cy + o), new Point(cx + o, cy + o - arm) });
        }
        g.SmoothingMode = SmoothingMode.None;
        using (Brush b = new SolidBrush(pal.Blue))
        {
            // Top-left finder square
            g.FillRectangle(b, cx - 5, cy - 5, 4, 4);
            // Top-right finder square
            g.FillRectangle(b, cx + 1, cy - 5, 4, 4);
            // Bottom-left finder square
            g.FillRectangle(b, cx - 5, cy + 1, 4, 4);
            // Bottom-right data modules
            g.FillRectangle(b, cx + 1, cy + 1, 2, 2);
            g.FillRectangle(b, cx + 3, cy + 3, 2, 2);
        }
        PaintFocusRing(sender, e);
    }

    void SetStatus(string text, bool error, bool ok)
    {
        status.Text = text;
        status.ForeColor = error ? pal.Red : (ok ? pal.Green : pal.Muted);
    }

    int NaturalContentH()
    {
        bool hasAccounts = accounts.Count > 0;
        int headerOff = HeaderH + 1;
        int topOff = hasAccounts ? 30 : 0;
        int footerH = FooterH + topOff;
        int rawH = hasAccounts ? accounts.Count * CodeList.RowH : EmptyH;
        int maxH = Math.Max(CodeList.RowH * 2, Screen.FromPoint(Cursor.Position).WorkingArea.Height - footerH - headerOff - 24);
        return Math.Min(rawH, maxH) + topOff;
    }

    void ApplyContentHeight(int contentH)
    {
        bool hasAccounts = accounts.Count > 0;
        int totalW = CodeList.RowW;
        int headerOff = HeaderH + 1;
        int topOff = hasAccounts ? 30 : 0;
        int footerH = FooterH + topOff;
        int listH = Math.Max(0, contentH - topOff);

        header.SetBounds(1, 1, totalW, HeaderH);
        int exportW = 74;
        int importW = 74;
        int updateW = 68;
        int exportX = totalW - 8 - exportW;
        int importX = exportX - 6 - importW;
        int updateX = importX - 6 - updateW;
        btnExport.SetBounds(exportX, (HeaderH - 26) / 2, exportW, 26);
        btnImport.SetBounds(importX, (HeaderH - 26) / 2, importW, 26);
        btnUpdate.SetBounds(updateX, (HeaderH - 24) / 2, updateW, 24);
        btnUpdate.Visible = hasUpdate;

        list.SetBounds(1, 1 + headerOff, totalW, listH);
        footer.ShowCountdown = hasAccounts;
        footer.SetBounds(1, 1 + headerOff + listH, totalW, footerH);
        LayoutStatusRow();
        tbName.SetBounds(10, 40 + topOff, 88, 24);
        tbKey.SetBounds(104, 40 + topOff, totalW - 168, 24);
        btnAdd.SetBounds(totalW - 58, 39 + topOff, 48, tbName.Height + 2);

        int newW = totalW + 2;
        int newH = headerOff + listH + footerH + 2;
        if (Visible)
        {
            Rectangle wa = Screen.FromPoint(Cursor.Position).WorkingArea;
            SetBounds(wa.Right - newW - 8, wa.Bottom - newH - 8, newW, newH);
        }
        else
        {
            ClientSize = new Size(newW, newH);
        }
        list.Invalidate();
        footer.Invalidate();
    }

    void LayoutPopup()
    {
        StopHeightAnimation();
        ApplyContentHeight(NaturalContentH());
    }

    void StartHeightAnimation(int fromContentH)
    {
        int target = NaturalContentH();
        if (!Visible || Math.Abs(target - fromContentH) < 1)
        {
            StopHeightAnimation();
            ApplyContentHeight(target);
            return;
        }
        heightAnimFrom = fromContentH;
        heightAnimTo = target;
        heightAnimStart = CodeList.NowSeconds();
        heightAnimating = true;
        timer.Interval = 16;
    }

    void StopHeightAnimation()
    {
        heightAnimating = false;
        if (timer.Interval != 45) timer.Interval = 45;
    }

    void TickHeightAnimation()
    {
        if (!heightAnimating) return;
        double p = (CodeList.NowSeconds() - heightAnimStart) / HeightAnimSec;
        if (p >= 1.0)
        {
            StopHeightAnimation();
            ApplyContentHeight(heightAnimTo);
            return;
        }
        if (p < 0.0) p = 0.0;
        double inv = 1.0 - p;
        double eased = 1.0 - inv * inv * inv;
        int cur = (int)Math.Round(heightAnimFrom + (heightAnimTo - heightAnimFrom) * eased);
        ApplyContentHeight(cur);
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

    bool CopyAccount(Account a)
    {
        if (a == null || string.IsNullOrEmpty(a.Code)) return false;
        SafeClipboard.SetSensitive(a.Code, 30);
        return true;
    }

    void CopyAndClose(Account a)
    {
        if (!CopyAccount(a)) return;
        list.MarkCopied(a);
        string name = a.Name;
        HidePopup(true);
        if (AccountCopied != null) AccountCopied(name);
    }

    void ShowRowContextMenu(Account a, Point screenPos)
    {
        contextMenuAccount = a;
        contextMenuOpen = true;
        rowMenu.Show(screenPos);
    }

    void DeleteAccount(Account a)
    {
        int idx = accounts.IndexOf(a);
        if (idx < 0) return;
        int prevContentH = list.Height + (accounts.Count > 0 ? 30 : 0);
        accounts.RemoveAt(idx);
        try { Store.Save(accounts); }
        catch (IOException)
        {
            accounts.Insert(idx, a);
            SetStatus("Could not save", true, false);
            return;
        }

        ResetTypeAhead();
        ClearRestoredStatus();
        list.ClearCopiedIfSame(a);
        list.RemoveRevealState(a);
        pendingUndoAccount = a;
        pendingUndoIndex = idx;
        pendingUndoUntil = CodeList.NowSeconds() + UndoDurationSec;
        Store.SaveUndo(a, idx, pendingUndoUntil);
        showingUndoStatus = true;

        if (accounts.Count == 0) list.SelectRow(-1);
        else list.SelectRow(Math.Min(idx, accounts.Count - 1), NaturalContentH() - 30);
        UpdateUndoUi();
        StartHeightAnimation(prevContentH);
        list.Invalidate();
        btnUndo.Focus();
    }

    void UndoDelete()
    {
        Account a = pendingUndoAccount;
        if (a == null) return;
        int insertAt = pendingUndoIndex;
        if (Store.Has(accounts, a.Name))
        {
            ClearUndoState(false);
            SetStatus("'" + a.Name + "' already exists", true, false);
            return;
        }
        int prevContentH = list.Height + (accounts.Count > 0 ? 30 : 0);
        if (insertAt < 0) insertAt = 0;
        if (insertAt > accounts.Count) insertAt = accounts.Count;
        accounts.Insert(insertAt, a);
        try { Store.Save(accounts); }
        catch (IOException)
        {
            accounts.RemoveAt(insertAt);
            SetStatus("Could not save", true, false);
            return;
        }

        ResetTypeAhead();
        ClearUndoState(false);
        UpdateCodes();
        if (accounts.Count == 1) footer.ResetAnimation();
        int targetListH = NaturalContentH() - (accounts.Count > 0 ? 30 : 0);
        list.SelectRow(insertAt, targetListH);
        list.Focus();
        showingRestoredStatus = true;
        restoredStatusUntil = CodeList.NowSeconds() + RestoredDurationSec;
        SetStatus("Restored " + a.Name, false, true);
        StartHeightAnimation(prevContentH);
    }

    static Color BlendColor(Color from, Color to, float t)
    {
        if (t < 0f) t = 0f;
        if (t > 1f) t = 1f;
        return Color.FromArgb(
            (int)Math.Round(from.R + (to.R - from.R) * t),
            (int)Math.Round(from.G + (to.G - from.G) * t),
            (int)Math.Round(from.B + (to.B - from.B) * t));
    }

    void ClearRestoredStatus()
    {
        showingRestoredStatus = false;
        restoredStatusUntil = 0.0;
    }

    void TickRestoredStatus()
    {
        if (!showingRestoredStatus) return;
        double remaining = restoredStatusUntil - CodeList.NowSeconds();
        if (remaining <= 0.0)
        {
            ClearRestoredStatus();
            if (!showingUndoStatus) SetStatus("Add account", false, false);
            return;
        }
        if (remaining >= RestoredFadeSec)
        {
            status.ForeColor = pal.Green;
        }
        else
        {
            float fade = 1f - (float)(remaining / RestoredFadeSec);
            status.ForeColor = BlendColor(pal.Green, pal.RowAlt, fade);
        }
    }

    void LayoutStatusRow()
    {
        int totalW = CodeList.RowW;
        int topOff = accounts.Count > 0 ? 30 : 0;
        bool undoActive = pendingUndoAccount != null && CodeList.NowSeconds() < pendingUndoUntil;
        if (undoActive)
        {
            btnQrScan.Visible = false;
            btnUndo.Visible = true;
            status.SetBounds(10, 10 + topOff, totalW - 10 - UndoBtnW - UndoGap - 10, 20);
            btnUndo.SetBounds(totalW - 10 - UndoBtnW, 7 + topOff, UndoBtnW, UndoBtnH);
            ApplyUndoFade();
        }
        else
        {
            btnUndo.Visible = false;
            btnQrScan.Visible = true;
            status.SetBounds(10, 10 + topOff, totalW - 48, 20);
            btnQrScan.SetBounds(totalW - 36, 6 + topOff, 26, 26);
        }
    }

    void ApplyUndoFade()
    {
        if (pendingUndoAccount == null) return;
        double remaining = pendingUndoUntil - CodeList.NowSeconds();
        if (remaining < 0.0) remaining = 0.0;
        float progress = 1f - (float)(remaining / UndoDurationSec);
        if (progress < 0f) progress = 0f;
        if (progress > 1f) progress = 1f;
        float blendT = 0.5f * progress; // fade from 100% down to 50%
        Color bg = BlendColor(pal.Blue, pal.RowAlt, blendT);
        Color fg = BlendColor(Color.White, pal.RowAlt, blendT);
        if (bg != lastUndoBack || fg != lastUndoFore)
        {
            lastUndoBack = bg;
            lastUndoFore = fg;
            btnUndo.BackColor = bg;
            btnUndo.ForeColor = fg;
            btnUndo.FlatAppearance.MouseOverBackColor = Color.FromArgb(
                Math.Min(255, bg.R + 18),
                Math.Min(255, bg.G + 18),
                Math.Min(255, bg.B + 18));
            btnUndo.FlatAppearance.MouseDownBackColor = Color.FromArgb(
                Math.Max(0, bg.R - 18),
                Math.Max(0, bg.G - 18),
                Math.Max(0, bg.B - 18));
        }
    }

    void TickUndoAnimation()
    {
        if (pendingUndoAccount != null && CodeList.NowSeconds() < pendingUndoUntil)
            ApplyUndoFade();
    }

    void ClearUndoState(bool resetStatus)
    {
        pendingUndoAccount = null;
        pendingUndoIndex = -1;
        pendingUndoUntil = 0.0;
        lastUndoBack = Color.Empty;
        lastUndoFore = Color.Empty;
        Store.ClearUndo();
        if (resetStatus || showingUndoStatus)
        {
            showingUndoStatus = false;
            if (resetStatus) SetStatus("Add account", false, false);
        }
        LayoutStatusRow();
    }

    void UpdateUndoUi()
    {
        if (pendingUndoAccount != null && CodeList.NowSeconds() < pendingUndoUntil)
        {
            lastUndoBack = Color.Empty;
            lastUndoFore = Color.Empty;
            showingUndoStatus = true;
            SetStatus("Deleted " + pendingUndoAccount.Name, true, false);
            LayoutStatusRow();
        }
        else
        {
            ClearUndoState(showingUndoStatus);
        }
    }

    void CheckUndoExpired()
    {
        if (pendingUndoAccount != null && CodeList.NowSeconds() >= pendingUndoUntil)
            ClearUndoState(showingUndoStatus);
    }

    void AddAccount()
    {
        string name = tbName.Text.Trim();
        string key = Totp.Normalize(tbKey.Text);
        if (!Regex.IsMatch(name, "^[A-Za-z0-9 ._-]+$")) { SetStatus("Name: letters, digits, spaces, . _ - only", true, false); return; }
        if (!Totp.IsValid(key)) { SetStatus("Key must be base32 (A-Z, 2-7)", true, false); return; }
        if (Store.Has(accounts, name)) { SetStatus("'" + name + "' already exists", true, false); return; }

        int prevContentH = list.Height + (accounts.Count > 0 ? 30 : 0);
        Account a = Store.Make(name, key);
        accounts.Add(a);
        try { Store.Save(accounts); }
        catch (IOException) { accounts.Remove(a); SetStatus("Could not save", true, false); return; }

        ClearUndoState(false);
        ClearRestoredStatus();
        tbName.Clear();
        tbKey.Clear();
        UpdateCodes();
        if (accounts.Count == 1) footer.ResetAnimation();
        int targetListH = NaturalContentH() - (accounts.Count > 0 ? 30 : 0);
        list.SelectRow(accounts.Count - 1, targetListH);
        list.Focus();
        SetStatus("Added " + name, false, true);
        StartHeightAnimation(prevContentH);
    }

    Point PopupLocation()
    {
        Rectangle wa = Screen.FromPoint(Cursor.Position).WorkingArea;
        return new Point(wa.Right - Width - 8, wa.Bottom - Height - 8);
    }

    public void TogglePopup()
    {
        if (Visible) HidePopup(true);
        else ShowPopup();
    }

    public void SetUpdateAvailable(Version version)
    {
        if (version != null)
        {
            string ver = Updater.FormatVersion(version);
            hasUpdate = true;
            tip.SetToolTip(btnUpdate, "Install update " + ver + "...");
        }
        else
        {
            hasUpdate = false;
        }
        LayoutPopup();
        if (Visible) Location = PopupLocation();
    }

    void StartMouseHook()
    {
        if (mouseHook != IntPtr.Zero) return;
        IntPtr hMod = Win32.GetModuleHandle(null);
        mouseHook = Win32.SetWindowsHookEx(Win32.WH_MOUSE_LL, mouseProc, hMod, 0);
    }

    void StopMouseHook()
    {
        if (mouseHook != IntPtr.Zero)
        {
            Win32.UnhookWindowsHookEx(mouseHook);
            mouseHook = IntPtr.Zero;
        }
    }

    IntPtr MouseHookCallback(int nCode, IntPtr wParam, IntPtr lParam)
    {
        if (nCode >= 0 && Visible)
        {
            int msg = wParam.ToInt32();
            if (msg == Win32.WM_LBUTTONDOWN || msg == Win32.WM_RBUTTONDOWN ||
                msg == Win32.WM_MBUTTONDOWN || msg == Win32.WM_XBUTTONDOWN)
            {
                // Compare in logical process coordinates (Cursor.Position) so WH_MOUSE_LL's
                // physical pixels don't mismatch Form.Bounds on DPI-scaled displays (e.g. 125%/150%).
                try
                {
                    BeginInvoke(new MethodInvoker(delegate
                    {
                        if (!contextMenuOpen && Visible && !Bounds.Contains(Cursor.Position))
                            HidePopup(false);
                    }));
                }
                catch (InvalidOperationException) { }
            }
        }
        return Win32.CallNextHookEx(mouseHook, nCode, wParam, lParam);
    }

    public void ShowPopup()
    {
        if (!Visible)
        {
            IntPtr fg = Win32.GetForegroundWindow();
            if (fg != IntPtr.Zero && fg != Handle) prevForeground = fg;
        }
        ResetTypeAhead();
        CheckUndoExpired();
        ClearRestoredStatus();
        showingUndoStatus = false;
        SetStatus("Add account", false, false);
        LayoutPopup();
        Location = PopupLocation();
        UpdateUndoUi();
        UpdateCodes();
        list.CheckCopyExpired();
        list.Invalidate();
        footer.ResetAnimation();
        bool undoActive = pendingUndoAccount != null && CodeList.NowSeconds() < pendingUndoUntil;
        if (undoActive)
        {
            if (accounts.Count > 0 && list.Selected < 0) list.SelectRow(0);
            ActiveControl = btnUndo;
            timer.Start();
            Show();
            Win32.ForceForeground(Handle);
            Activate();
            btnUndo.Focus();
        }
        else if (accounts.Count == 0)
        {
            ActiveControl = tbKey;
            timer.Start();
            Show();
            Win32.ForceForeground(Handle);
            Activate();
            tbKey.Focus();
        }
        else
        {
            if (list.Selected < 0) list.SelectRow(0);
            ActiveControl = list;
            timer.Start();
            Show();
            Win32.ForceForeground(Handle);
            Activate();
            list.Focus();
        }
        StartMouseHook();
    }

    public void RefreshAfterImport(int added)
    {
        ShowPopup();
        if (added > 0 && accounts.Count >= added)
            list.SelectRow(accounts.Count - added);
        SetStatus("Imported " + added + " account(s)", false, true);
    }

    public void RefreshAfterQuickScan(int added, string singleName)
    {
        ShowPopup();
        if (added > 0 && accounts.Count >= added)
            list.SelectRow(accounts.Count - added);
        string msg = (added == 1 && !string.IsNullOrEmpty(singleName))
            ? ("Added " + singleName)
            : ("Imported " + added + " account(s)");
        SetStatus(msg, false, true);
    }

    public void ShowStatusMessage(string msg, bool isError)
    {
        ShowPopup();
        SetStatus(msg, isError, !isError);
    }

    public void HidePopup()
    {
        HidePopup(false);
    }

    public void HidePopup(bool restoreFocus)
    {
        ResetTypeAhead();
        StopHeightAnimation();
        list.ResetHover();
        if (contextMenuOpen) { rowMenu.Close(); contextMenuOpen = false; }
        contextMenuAccount = null;
        StopMouseHook();
        timer.Stop();
        Hide();
        LastHideUtc = DateTime.UtcNow;
        IntPtr target = prevForeground;
        prevForeground = IntPtr.Zero;
        if (restoreFocus && target != IntPtr.Zero && target != Handle && Win32.IsWindow(target))
            Win32.SetForegroundWindow(target);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            timer.Dispose();
            rowMenu.Dispose();
            tip.Dispose();
            StopMouseHook();
        }
        base.Dispose(disposing);
    }

    Control FocusedControl()
    {
        Control c = this;
        while (c is ContainerControl && ((ContainerControl)c).ActiveControl != null)
            c = ((ContainerControl)c).ActiveControl;
        return c;
    }

    void ResetTypeAhead()
    {
        typeAhead = "";
        typeAheadTime = DateTime.MinValue;
    }

    int FindFirstPrefixMatch(string prefix)
    {
        for (int i = 0; i < accounts.Count; i++)
        {
            string name = accounts[i].Name;
            if (name != null && name.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                return i;
        }
        return -1;
    }

    static bool AllSameChar(string s, char ch)
    {
        if (s.Length < 2) return false;
        for (int i = 0; i < s.Length; i++)
            if (s[i] != ch) return false;
        return true;
    }

    void HandleTypeAheadChar(char raw)
    {
        if (accounts.Count == 0) return;
        if ((Control.ModifierKeys & (Keys.Control | Keys.Alt)) != 0) return;
        if (char.IsControl(raw)) return;

        DateTime now = DateTime.UtcNow;
        if (typeAhead.Length > 0 && (now - typeAheadTime).TotalMilliseconds > TypeAheadTimeoutMs)
            typeAhead = "";

        char ch = char.ToLowerInvariant(raw);
        if (ch == ' ' && typeAhead.Length == 0) return;

        typeAheadTime = now;
        string next = typeAhead + ch;
        int match = FindFirstPrefixMatch(next);
        if (match >= 0)
        {
            typeAhead = next;
            list.SelectRow(match);
            return;
        }

        if (AllSameChar(next, ch))
        {
            int n = accounts.Count;
            int start = (list.Selected >= 0 ? list.Selected + 1 : 0) % n;
            string single = ch.ToString();
            for (int off = 0; off < n; off++)
            {
                int idx = (start + off) % n;
                string name = accounts[idx].Name;
                if (name != null && name.StartsWith(single, StringComparison.OrdinalIgnoreCase))
                {
                    typeAhead = single;
                    list.SelectRow(idx);
                    return;
                }
            }
        }

        typeAhead = next;
    }

    bool HandleTypeAheadBackspace()
    {
        if (typeAhead.Length == 0) return false;
        DateTime now = DateTime.UtcNow;
        if ((now - typeAheadTime).TotalMilliseconds > TypeAheadTimeoutMs)
        {
            ResetTypeAhead();
            return false;
        }
        typeAhead = typeAhead.Substring(0, typeAhead.Length - 1);
        typeAheadTime = now;
        if (typeAhead.Length > 0)
        {
            int match = FindFirstPrefixMatch(typeAhead);
            if (match >= 0) list.SelectRow(match);
        }
        return true;
    }

    // Keyboard: in the list Up/Down/Home/End move, typing focuses a matching account,
    // Enter copies + closes + restores focus, and Esc closes + restores focus from anywhere in the popup.
    // Tab goes to the Name box; in the add form Enter moves on / adds, Up returns to the list.
    protected override bool ProcessCmdKey(ref Message msg, Keys keyData)
    {
        Control active = FocusedControl();
        bool inList = (active == list);
        bool inInput = (active == tbName || active == tbKey);

        if (keyData == Keys.Escape)
        {
            ResetTypeAhead();
            HidePopup(true);
            return true;
        }
        if (inList)
        {
            if (keyData == Keys.Back)
            {
                if (HandleTypeAheadBackspace()) return true;
            }
            if (keyData == Keys.Tab || keyData == (Keys.Tab | Keys.Shift))
            {
                ResetTypeAhead();
            }
            if (keyData == Keys.Down)
            {
                ResetTypeAhead();
                if (accounts.Count > 0) list.SelectRow((list.Selected + 1) % accounts.Count);
                return true;
            }
            if (keyData == Keys.Up)
            {
                ResetTypeAhead();
                if (accounts.Count > 0) list.SelectRow(list.Selected <= 0 ? accounts.Count - 1 : list.Selected - 1);
                return true;
            }
            if (keyData == Keys.Home) { ResetTypeAhead(); list.SelectRow(0); return true; }
            if (keyData == Keys.End) { ResetTypeAhead(); list.SelectRow(accounts.Count - 1); return true; }
            if (keyData == Keys.Enter)
            {
                ResetTypeAhead();
                if (list.Selected >= 0 && list.Selected < accounts.Count)
                    CopyAndClose(accounts[list.Selected]);
                return true;
            }
            if (keyData == Keys.Delete)
            {
                ResetTypeAhead();
                if (list.Selected >= 0 && list.Selected < accounts.Count)
                    DeleteAccount(accounts[list.Selected]);
                return true;
            }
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

// ---------------------------------------------------------------- screen QR snip overlay

class ScreenSnipForm : Form
{
    readonly Bitmap screenBmp;
    readonly Rectangle virtualBounds;
    bool dragging;
    Point startPt;
    Rectangle selRect = Rectangle.Empty;

    public Bitmap CapturedRegion;

    public ScreenSnipForm()
    {
        virtualBounds = SystemInformation.VirtualScreen;
        screenBmp = new Bitmap(virtualBounds.Width, virtualBounds.Height, PixelFormat.Format32bppArgb);
        using (Graphics g = Graphics.FromImage(screenBmp))
            g.CopyFromScreen(virtualBounds.Left, virtualBounds.Top, 0, 0, virtualBounds.Size);

        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        Bounds = virtualBounds;
        TopMost = true;
        ShowInTaskbar = false;
        Cursor = Cursors.Cross;
        DoubleBuffered = true;
        KeyPreview = true;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.DrawImageUnscaled(screenBmp, 0, 0);
        using (SolidBrush dim = new SolidBrush(Color.FromArgb(115, 10, 14, 24)))
            g.FillRectangle(dim, ClientRectangle);

        if (selRect.Width > 0 && selRect.Height > 0)
        {
            g.DrawImage(screenBmp, selRect, selRect, GraphicsUnit.Pixel);
            using (Pen border = new Pen(Color.FromArgb(90, 150, 255), 2f))
                g.DrawRectangle(border, selRect);
        }

        string hint = "Drag around the QR code to extract its link  (Esc to cancel)";
        Rectangle screen = Screen.FromPoint(Cursor.Position).Bounds;
        int sx = screen.Left - virtualBounds.Left;
        int sy = screen.Top - virtualBounds.Top;
        Size sz = TextRenderer.MeasureText(hint, Fonts.Name);
        Rectangle pill = new Rectangle(sx + (screen.Width - sz.Width - 28) / 2, sy + 24, sz.Width + 28, sz.Height + 14);
        using (SolidBrush bg = new SolidBrush(Color.FromArgb(220, 22, 26, 36)))
            g.FillRectangle(bg, pill);
        using (Pen bp = new Pen(Color.FromArgb(90, 150, 255)))
            g.DrawRectangle(bp, pill);
        TextRenderer.DrawText(g, hint, Fonts.Name, pill, Color.White,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        if (e.Button == MouseButtons.Right) { DialogResult = DialogResult.Cancel; Close(); return; }
        if (e.Button != MouseButtons.Left) return;
        dragging = true;
        startPt = e.Location;
        selRect = Rectangle.Empty;
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        if (!dragging) return;
        int x = Math.Min(startPt.X, e.X);
        int y = Math.Min(startPt.Y, e.Y);
        int w = Math.Abs(e.X - startPt.X);
        int h = Math.Abs(e.Y - startPt.Y);
        selRect = new Rectangle(x, y, w, h);
        Invalidate();
    }

    protected override void OnMouseUp(MouseEventArgs e)
    {
        if (!dragging || e.Button != MouseButtons.Left) return;
        dragging = false;
        Rectangle r = Rectangle.Intersect(selRect, new Rectangle(0, 0, screenBmp.Width, screenBmp.Height));
        if (r.Width >= 16 && r.Height >= 16)
        {
            CapturedRegion = new Bitmap(r.Width, r.Height, PixelFormat.Format32bppArgb);
            using (Graphics g = Graphics.FromImage(CapturedRegion))
                g.DrawImage(screenBmp, new Rectangle(0, 0, r.Width, r.Height), r, GraphicsUnit.Pixel);
            DialogResult = DialogResult.OK;
        }
        else
        {
            DialogResult = DialogResult.Cancel;
        }
        Close();
    }

    protected override void OnKeyDown(KeyEventArgs e)
    {
        if (e.KeyCode == Keys.Escape) { DialogResult = DialogResult.Cancel; Close(); return; }
        base.OnKeyDown(e);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing && screenBmp != null) screenBmp.Dispose();
        base.Dispose(disposing);
    }
}

// ---------------------------------------------------------------- DirectShow webcam capture + live QR scanner

class CameraDevice
{
    public string Name;
    public IMoniker Moniker;
    public override string ToString() { return Name; }
}

sealed class CameraCapture : IDisposable
{
    static readonly Guid CLSID_SystemDeviceEnum = new Guid("62BE5D10-60EB-11D0-BD3B-00A0C911CE86");
    static readonly Guid CLSID_VideoInputDeviceCategory = new Guid("860BB310-5D01-11D0-BD3B-00A0C911CE86");
    static readonly Guid CLSID_FilterGraph = new Guid("E436EBB3-524F-11CE-9F53-0020AF0BA770");
    static readonly Guid CLSID_CaptureGraphBuilder2 = new Guid("BF87B6E1-8C27-11D0-B3F0-00AA003761C5");
    static readonly Guid CLSID_SampleGrabber = new Guid("C1F400A0-3F08-11D3-9F0B-006008039E37");
    static readonly Guid CLSID_NullRenderer = new Guid("C1F400A4-3F08-11D3-9F0B-006008039E37");
    static readonly Guid PIN_CATEGORY_CAPTURE = new Guid("FB6C4281-0353-11D1-905F-0000C0CC16BA");
    static readonly Guid MEDIATYPE_Video = new Guid("73646976-0000-0010-8000-00AA00389B71");
    static readonly Guid MEDIASUBTYPE_RGB24 = new Guid("E436EB7D-524F-11CE-9F53-0020AF0BA770");
    static readonly Guid FORMAT_VideoInfo = new Guid("05589F80-C356-11CE-BF01-00AA0055595A");
    static readonly Guid FORMAT_VideoInfo2 = new Guid("F72A76A0-EB0A-11D0-ACE4-0000C0CC16BA");

    [ComImport, Guid("29840822-5B84-11D0-BD3B-00A0C911CE86"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ICreateDevEnum
    {
        [PreserveSig] int CreateClassEnumerator([In] ref Guid pType, out IEnumMoniker ppEnumMoniker, int dwFlags);
    }

    [ComImport, Guid("55272A00-42CB-11CE-8135-00AA004BB851"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyBag
    {
        [PreserveSig] int Read([In, MarshalAs(UnmanagedType.LPWStr)] string pszPropName, out object pVar, [In] IntPtr pErrorLog);
        [PreserveSig] int Write([In, MarshalAs(UnmanagedType.LPWStr)] string pszPropName, [In] ref object pVar);
    }

    [ComImport, Guid("56a86895-0ad4-11ce-b03a-0020af0ba770"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IBaseFilter { }

    [ComImport, Guid("56a868a9-0ad4-11ce-b03a-0020af0ba770"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IGraphBuilder
    {
        [PreserveSig] int AddFilter([In] IBaseFilter pFilter, [In, MarshalAs(UnmanagedType.LPWStr)] string pName);
        [PreserveSig] int RemoveFilter([In] IBaseFilter pFilter);
        [PreserveSig] int EnumFilters(out IntPtr ppEnum);
        [PreserveSig] int FindFilterByName([In, MarshalAs(UnmanagedType.LPWStr)] string pName, out IBaseFilter ppFilter);
        [PreserveSig] int ConnectDirect([In] IntPtr ppinOut, [In] IntPtr ppinIn, [In] IntPtr pmt);
        [PreserveSig] int Reconnect([In] IntPtr ppin);
        [PreserveSig] int Disconnect([In] IntPtr ppin);
        [PreserveSig] int SetDefaultSyncSource();
        [PreserveSig] int Connect([In] IntPtr ppinOut, [In] IntPtr ppinIn);
        [PreserveSig] int Render([In] IntPtr ppinOut);
        [PreserveSig] int RenderFile([In, MarshalAs(UnmanagedType.LPWStr)] string lpcwstrFile, [In, MarshalAs(UnmanagedType.LPWStr)] string lpcwstrPlayList);
        [PreserveSig] int AddSourceFilter([In, MarshalAs(UnmanagedType.LPWStr)] string lpcwstrFileName, [In, MarshalAs(UnmanagedType.LPWStr)] string lpcwstrFilterName, out IBaseFilter ppFilter);
        [PreserveSig] int SetLogFile(IntPtr hFile);
        [PreserveSig] int Abort();
        [PreserveSig] int ShouldOperationContinue();
    }

    [ComImport, Guid("93E5A4E0-2D50-11d2-ABFA-00A0C9C6E38D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ICaptureGraphBuilder2
    {
        [PreserveSig] int SetFiltergraph([In] IGraphBuilder pfg);
        [PreserveSig] int GetFiltergraph(out IGraphBuilder ppfg);
        [PreserveSig] int SetOutputFileName([In] ref Guid pType, [In, MarshalAs(UnmanagedType.LPWStr)] string lpstrFile, out IBaseFilter ppbf, out IntPtr ppSink);
        [PreserveSig] int FindInterface([In] IntPtr pCategory, [In] IntPtr pType, [In] IBaseFilter pbf, [In] ref Guid riid, out IntPtr ppint);
        [PreserveSig] int RenderStream([In] IntPtr pCategory, [In] IntPtr pType, [In, MarshalAs(UnmanagedType.IUnknown)] object pSource, [In] IBaseFilter pfCompressor, [In] IBaseFilter pfRenderer);
        [PreserveSig] int ControlStream([In] IntPtr pCategory, [In] IntPtr pType, [In] IBaseFilter pFilter, IntPtr pstart, IntPtr pstop, short wStartCookie, short wStopCookie);
        [PreserveSig] int AllocCapFile([In, MarshalAs(UnmanagedType.LPWStr)] string lpstr, long dwlSize);
        [PreserveSig] int CopyCaptureFile([In, MarshalAs(UnmanagedType.LPWStr)] string lpwstrOld, [In, MarshalAs(UnmanagedType.LPWStr)] string lpwstrNew, int fAllowEsc, IntPtr pSink);
        [PreserveSig] int FindPin([In, MarshalAs(UnmanagedType.IUnknown)] object pSource, int pindir, [In] IntPtr pCategory, [In] IntPtr pType, [MarshalAs(UnmanagedType.Bool)] bool fUnconnected, int num, out IntPtr ppPin);
    }

    [ComImport, Guid("56a868b1-0ad4-11ce-b03a-0020af0ba770"), InterfaceType(ComInterfaceType.InterfaceIsDual)]
    interface IMediaControl
    {
        [PreserveSig] int Run();
        [PreserveSig] int Pause();
        [PreserveSig] int Stop();
        [PreserveSig] int GetState(int msTimeout, out int pfs);
        [PreserveSig] int RenderFile([In, MarshalAs(UnmanagedType.BStr)] string strFilename);
        [PreserveSig] int AddSourceFilter([In, MarshalAs(UnmanagedType.BStr)] string strFilename, [MarshalAs(UnmanagedType.IDispatch)] out object ppUnk);
        [PreserveSig] int get_FilterCollection([MarshalAs(UnmanagedType.IDispatch)] out object ppUnk);
        [PreserveSig] int get_RegFilterCollection([MarshalAs(UnmanagedType.IDispatch)] out object ppUnk);
        [PreserveSig] int StopWhenReady();
    }

    [ComImport, Guid("6B652FFF-11FE-4fce-92ad-0266b5d7c78f"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ISampleGrabber
    {
        [PreserveSig] int SetOneShot([In, MarshalAs(UnmanagedType.Bool)] bool OneShot);
        [PreserveSig] int SetMediaType([In] AM_MEDIA_TYPE pmt);
        [PreserveSig] int GetConnectedMediaType([Out] AM_MEDIA_TYPE pmt);
        [PreserveSig] int SetBufferSamples([In, MarshalAs(UnmanagedType.Bool)] bool BufferThem);
        [PreserveSig] int GetCurrentBuffer(ref int pBufferSize, IntPtr pBuffer);
        [PreserveSig] int GetCurrentSample(out IntPtr ppSample);
        [PreserveSig] int SetCallback(IntPtr pCallback, int WhichMethodToCallback);
    }

    [StructLayout(LayoutKind.Sequential)]
    class AM_MEDIA_TYPE
    {
        public Guid majorType;
        public Guid subType;
        [MarshalAs(UnmanagedType.Bool)] public bool fixedSizeSamples;
        [MarshalAs(UnmanagedType.Bool)] public bool temporalCompression;
        public int sampleSize;
        public Guid formatType;
        public IntPtr unkPtr;
        public int formatSize;
        public IntPtr formatPtr;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct VIDEOINFOHEADER
    {
        public int srcLeft, srcTop, srcRight, srcBottom;
        public int dstLeft, dstTop, dstRight, dstBottom;
        public int bitRate;
        public int bitErrorRate;
        public long avgTimePerFrame;
        public int biSize;
        public int biWidth;
        public int biHeight;
        public short biPlanes;
        public short biBitCount;
        public int biCompression;
        public int biSizeImage;
        public int biXPelsPerMeter;
        public int biYPelsPerMeter;
        public int biClrUsed;
        public int biClrImportant;
    }

    IGraphBuilder graph;
    ICaptureGraphBuilder2 capture;
    IMediaControl control;
    ISampleGrabber grabber;
    IBaseFilter sourceFilter;
    IBaseFilter grabberFilter;
    IBaseFilter nullFilter;
    IntPtr rawBuf = IntPtr.Zero;
    int rawBufSize;
    byte[] managedBuf;

    public int FrameWidth { get; private set; }
    public int FrameHeight { get; private set; }
    bool topDown;

    public static List<CameraDevice> ListDevices()
    {
        List<CameraDevice> list = new List<CameraDevice>();
        ICreateDevEnum devEnum = null;
        IEnumMoniker enumMon = null;
        IntPtr fetched = Marshal.AllocHGlobal(4);
        try
        {
            Type t = Type.GetTypeFromCLSID(CLSID_SystemDeviceEnum);
            if (t == null) return list;
            devEnum = (ICreateDevEnum)Activator.CreateInstance(t);
            Guid cat = CLSID_VideoInputDeviceCategory;
            int hr = devEnum.CreateClassEnumerator(ref cat, out enumMon, 0);
            if (hr != 0 || enumMon == null) return list;

            IMoniker[] mon = new IMoniker[1];
            Guid bagIid = typeof(IPropertyBag).GUID;
            while (enumMon.Next(1, mon, fetched) == 0 && Marshal.ReadInt32(fetched) > 0)
            {
                string name = "Camera " + (list.Count + 1);
                object bagObj = null;
                try
                {
                    mon[0].BindToStorage(null, null, ref bagIid, out bagObj);
                    IPropertyBag bag = bagObj as IPropertyBag;
                    if (bag != null)
                    {
                        object v;
                        if (bag.Read("FriendlyName", out v, IntPtr.Zero) == 0 && v != null)
                            name = v.ToString();
                    }
                }
                catch (Exception) { }
                finally
                {
                    if (bagObj != null && Marshal.IsComObject(bagObj)) Marshal.ReleaseComObject(bagObj);
                }
                CameraDevice dev = new CameraDevice();
                dev.Name = name;
                dev.Moniker = mon[0];
                list.Add(dev);
            }
        }
        catch (Exception) { }
        finally
        {
            Marshal.FreeHGlobal(fetched);
            if (enumMon != null) Marshal.ReleaseComObject(enumMon);
            if (devEnum != null) Marshal.ReleaseComObject(devEnum);
        }
        return list;
    }

    public static void ReleaseDevices(List<CameraDevice> list)
    {
        if (list == null) return;
        foreach (CameraDevice d in list)
        {
            if (d.Moniker != null && Marshal.IsComObject(d.Moniker))
                Marshal.ReleaseComObject(d.Moniker);
            d.Moniker = null;
        }
        list.Clear();
    }

    public void Start(CameraDevice device)
    {
        Stop();
        if (device == null || device.Moniker == null)
            throw new InvalidOperationException("No camera selected.");

        IntPtr pCat = IntPtr.Zero;
        IntPtr pType = IntPtr.Zero;
        try
        {
            graph = (IGraphBuilder)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_FilterGraph));
            capture = (ICaptureGraphBuilder2)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_CaptureGraphBuilder2));
            control = (IMediaControl)graph;
            CheckHr(capture.SetFiltergraph(graph), "SetFiltergraph");

            Guid filterIid = typeof(IBaseFilter).GUID;
            object srcObj;
            device.Moniker.BindToObject(null, null, ref filterIid, out srcObj);
            sourceFilter = (IBaseFilter)srcObj;
            CheckHr(graph.AddFilter(sourceFilter, "VideoCapture"), "AddFilter(source)");

            grabberFilter = (IBaseFilter)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_SampleGrabber));
            grabber = (ISampleGrabber)grabberFilter;
            AM_MEDIA_TYPE mt = new AM_MEDIA_TYPE();
            mt.majorType = MEDIATYPE_Video;
            mt.subType = MEDIASUBTYPE_RGB24;
            CheckHr(grabber.SetMediaType(mt), "SetMediaType");
            CheckHr(grabber.SetBufferSamples(true), "SetBufferSamples");
            CheckHr(grabber.SetOneShot(false), "SetOneShot");
            CheckHr(graph.AddFilter(grabberFilter, "SampleGrabber"), "AddFilter(grabber)");

            nullFilter = (IBaseFilter)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_NullRenderer));
            CheckHr(graph.AddFilter(nullFilter, "NullRenderer"), "AddFilter(null)");

            pCat = AllocGuid(PIN_CATEGORY_CAPTURE);
            pType = AllocGuid(MEDIATYPE_Video);
            int hr = capture.RenderStream(pCat, pType, sourceFilter, grabberFilter, nullFilter);
            if (hr < 0)
                hr = capture.RenderStream(IntPtr.Zero, pType, sourceFilter, grabberFilter, nullFilter);
            CheckHr(hr, "RenderStream");

            AM_MEDIA_TYPE connected = new AM_MEDIA_TYPE();
            CheckHr(grabber.GetConnectedMediaType(connected), "GetConnectedMediaType");
            try
            {
                if (connected.formatPtr != IntPtr.Zero)
                {
                    if (connected.formatType == FORMAT_VideoInfo && connected.formatSize >= 88)
                    {
                        VIDEOINFOHEADER vih = (VIDEOINFOHEADER)Marshal.PtrToStructure(connected.formatPtr, typeof(VIDEOINFOHEADER));
                        FrameWidth = Math.Abs(vih.biWidth);
                        topDown = vih.biHeight < 0;
                        FrameHeight = Math.Abs(vih.biHeight);
                    }
                    else if (connected.formatType == FORMAT_VideoInfo2 && connected.formatSize >= 112)
                    {
                        // BITMAPINFOHEADER starts at byte offset 72 in VIDEOINFOHEADER2
                        FrameWidth = Math.Abs(Marshal.ReadInt32(connected.formatPtr, 76));
                        int h = Marshal.ReadInt32(connected.formatPtr, 80);
                        topDown = h < 0;
                        FrameHeight = Math.Abs(h);
                    }
                }
            }
            finally
            {
                if (connected.formatPtr != IntPtr.Zero) Marshal.FreeCoTaskMem(connected.formatPtr);
                if (connected.unkPtr != IntPtr.Zero) Marshal.Release(connected.unkPtr);
            }

            if (FrameWidth <= 0 || FrameHeight <= 0)
                throw new InvalidOperationException("Unsupported camera video format.");

            int startHr = control.Run();
            if (startHr < 0)
                throw new InvalidOperationException("Could not start camera stream (0x" + startHr.ToString("X8") + ").");
        }
        catch
        {
            Stop();
            throw;
        }
        finally
        {
            if (pCat != IntPtr.Zero) Marshal.FreeCoTaskMem(pCat);
            if (pType != IntPtr.Zero) Marshal.FreeCoTaskMem(pType);
        }
    }

    public Bitmap GrabFrame()
    {
        if (grabber == null || FrameWidth <= 0 || FrameHeight <= 0) return null;
        int needed = 0;
        int hr = grabber.GetCurrentBuffer(ref needed, IntPtr.Zero);
        if (hr < 0 || needed <= 0) return null;

        int srcStride = ((FrameWidth * 3) + 3) & ~3;
        if (needed < srcStride * FrameHeight) return null;

        if (rawBuf == IntPtr.Zero || needed > rawBufSize)
        {
            if (rawBuf != IntPtr.Zero) Marshal.FreeHGlobal(rawBuf);
            rawBuf = Marshal.AllocHGlobal(needed);
            rawBufSize = needed;
            managedBuf = new byte[needed];
        }

        hr = grabber.GetCurrentBuffer(ref needed, rawBuf);
        if (hr < 0) return null;
        Marshal.Copy(rawBuf, managedBuf, 0, Math.Min(needed, srcStride * FrameHeight));

        Bitmap bmp = new Bitmap(FrameWidth, FrameHeight, PixelFormat.Format24bppRgb);
        BitmapData bd = bmp.LockBits(new Rectangle(0, 0, FrameWidth, FrameHeight), ImageLockMode.WriteOnly, PixelFormat.Format24bppRgb);
        try
        {
            int dstStride = bd.Stride;
            int copyBytes = Math.Min(srcStride, Math.Abs(dstStride));
            for (int y = 0; y < FrameHeight; y++)
            {
                int srcRow = topDown ? y : (FrameHeight - 1 - y);
                IntPtr dstPtr = new IntPtr(bd.Scan0.ToInt64() + y * dstStride);
                Marshal.Copy(managedBuf, srcRow * srcStride, dstPtr, copyBytes);
            }
        }
        finally
        {
            bmp.UnlockBits(bd);
        }
        return bmp;
    }

    public void Stop()
    {
        try { if (control != null) control.Stop(); } catch (Exception) { }
        ReleaseCom(ref grabber);
        ReleaseCom(ref control);
        ReleaseCom(ref nullFilter);
        ReleaseCom(ref grabberFilter);
        ReleaseCom(ref sourceFilter);
        ReleaseCom(ref capture);
        ReleaseCom(ref graph);
        if (rawBuf != IntPtr.Zero) { Marshal.FreeHGlobal(rawBuf); rawBuf = IntPtr.Zero; rawBufSize = 0; }
        managedBuf = null;
        FrameWidth = 0;
        FrameHeight = 0;
    }

    static IntPtr AllocGuid(Guid g)
    {
        byte[] bytes = g.ToByteArray();
        IntPtr p = Marshal.AllocCoTaskMem(bytes.Length);
        Marshal.Copy(bytes, 0, p, bytes.Length);
        return p;
    }

    static void ReleaseCom<T>(ref T obj) where T : class
    {
        if (obj != null)
        {
            if (Marshal.IsComObject(obj)) Marshal.ReleaseComObject(obj);
            obj = null;
        }
    }

    static void CheckHr(int hr, string op)
    {
        if (hr < 0)
            throw new InvalidOperationException(op + " failed (0x" + hr.ToString("X8") + ").");
    }

    public void Dispose() { Stop(); }
}

class CameraViewPanel : Panel
{
    public CameraViewPanel()
    {
        SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer, true);
    }
}

class AntiGlareBackdrop : Form
{
    public AntiGlareBackdrop()
    {
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        Bounds = SystemInformation.VirtualScreen;
        BackColor = Color.Black;
        ShowInTaskbar = false;
        TopMost = true;
        Opacity = 0.98;
    }

    protected override bool ShowWithoutActivation { get { return true; } }
}

class CameraQrForm : Form
{
    [DllImport("user32.dll")]
    static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
    const uint SWP_NOMOVE = 0x0002;
    const uint SWP_NOSIZE = 0x0001;
    const uint SWP_NOACTIVATE = 0x0010;

    readonly ComboBox cbCamera = new ComboBox();
    readonly CheckBox chkDim = new CheckBox();
    readonly CheckBox chkMirror = new CheckBox();
    readonly CameraViewPanel preview = new CameraViewPanel();
    readonly Label lblStatus = new Label();
    readonly Button btnRetry = new Button();
    readonly Button btnCancel = new Button();
    readonly System.Windows.Forms.Timer frameTimer = new System.Windows.Forms.Timer();
    readonly Palette pal;

    AntiGlareBackdrop backdrop;
    CameraCapture capture = new CameraCapture();
    List<CameraDevice> devices = new List<CameraDevice>();
    Bitmap currentFrame;
    string errorMessage;
    volatile bool decoding;
    bool closing;
    bool found;
    bool loadingDevices;
    DateTime lastScanUtc = DateTime.MinValue;
    System.Windows.Forms.Timer doneTimer;

    public string ScannedText;

    public CameraQrForm()
    {
        // Always use low-glare dark UI while scanning to prevent laptop screen reflecting onto phone glass
        pal = new Palette
        {
            Border = Color.FromArgb(34, 36, 44),
            Bg = Color.FromArgb(10, 11, 14),
            RowAlt = Color.FromArgb(18, 20, 26),
            Input = Color.FromArgb(18, 20, 26),
            Name = Color.FromArgb(175, 180, 195),
            Muted = Color.FromArgb(115, 122, 138),
            Text = Color.FromArgb(205, 210, 222),
            Blue = Color.FromArgb(65, 120, 210),
            Red = Color.FromArgb(230, 95, 95),
            Green = Color.FromArgb(70, 190, 115),
            Sel = Color.FromArgb(32, 42, 62)
        };

        Rectangle wa = Screen.FromPoint(Cursor.Position).WorkingArea;
        int prevW = Math.Min(864, Math.Max(480, wa.Width - 120));
        int prevH = Math.Min((int)Math.Round(prevW * 9.0 / 16.0), Math.Max(320, wa.Height - 180));
        int cw = prevW + 32;
        int ch = prevH + 102;

        Text = "Scan QR Code with Camera";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        MinimizeBox = false;
        ShowInTaskbar = false;
        TopMost = true;
        ClientSize = new Size(cw, ch);
        BackColor = pal.Bg;

        cbCamera.DropDownStyle = ComboBoxStyle.DropDownList;
        cbCamera.Font = Fonts.Small;
        cbCamera.BackColor = pal.Input;
        cbCamera.ForeColor = pal.Text;
        cbCamera.FlatStyle = FlatStyle.Flat;
        cbCamera.SetBounds(16, 12, cw - 198, 24);
        cbCamera.SelectedIndexChanged += delegate { if (Visible && !closing && !loadingDevices) StartSelectedCamera(); };
        Controls.Add(cbCamera);

        chkDim.Text = "Anti-glare";
        chkDim.Font = Fonts.Small;
        chkDim.ForeColor = pal.Name;
        chkDim.BackColor = pal.Bg;
        chkDim.Checked = true;
        chkDim.SetBounds(cw - 172, 13, 86, 22);
        chkDim.CheckedChanged += delegate { UpdateBackdrop(); };
        Controls.Add(chkDim);

        chkMirror.Text = "Mirror";
        chkMirror.Font = Fonts.Small;
        chkMirror.ForeColor = pal.Name;
        chkMirror.BackColor = pal.Bg;
        chkMirror.Checked = true;
        chkMirror.SetBounds(cw - 80, 13, 66, 22);
        Controls.Add(chkMirror);

        preview.BackColor = Color.FromArgb(8, 9, 12);
        preview.SetBounds(16, 44, prevW, prevH);
        preview.Paint += PaintPreview;
        Controls.Add(preview);

        int bottomY = 44 + prevH + 12;
        lblStatus.AutoSize = false;
        lblStatus.Font = Fonts.Small;
        lblStatus.ForeColor = pal.Muted;
        lblStatus.SetBounds(16, bottomY, cw - 196, 32);
        lblStatus.TextAlign = ContentAlignment.MiddleLeft;
        Controls.Add(lblStatus);

        StyleBtn(btnRetry, "Retry", cw - 172, bottomY + 1, 72, 30);
        btnRetry.Click += delegate { LoadCamerasAndStart(); };
        Controls.Add(btnRetry);

        StyleBtn(btnCancel, "Cancel", cw - 92, bottomY + 1, 76, 30);
        btnCancel.Click += delegate { DialogResult = DialogResult.Cancel; Close(); };
        Controls.Add(btnCancel);

        CancelButton = btnCancel;

        frameTimer.Interval = 40;
        frameTimer.Tick += OnFrameTick;

        Shown += delegate
        {
            UpdateBackdrop();
            LoadCamerasAndStart();
        };
        FormClosing += delegate { Shutdown(); };
    }

    void UpdateBackdrop()
    {
        if (closing || IsDisposed)
        {
            CloseBackdrop();
            return;
        }
        if (chkDim.Checked)
        {
            if (backdrop == null || backdrop.IsDisposed)
            {
                backdrop = new AntiGlareBackdrop();
                backdrop.Click += delegate { if (!closing && !IsDisposed) { DialogResult = DialogResult.Cancel; Close(); } };
                backdrop.KeyDown += delegate(object s, KeyEventArgs e)
                {
                    if (e.KeyCode == Keys.Escape && !closing && !IsDisposed) { DialogResult = DialogResult.Cancel; Close(); }
                };
            }
            backdrop.Bounds = SystemInformation.VirtualScreen;
            if (!backdrop.Visible) backdrop.Show();
            // Place black backdrop directly underneath this camera dialog in Z-order
            SetWindowPos(backdrop.Handle, Handle, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
            Activate();
        }
        else
        {
            CloseBackdrop();
        }
    }

    void CloseBackdrop()
    {
        if (backdrop != null)
        {
            try
            {
                if (!backdrop.IsDisposed)
                {
                    backdrop.Hide();
                    backdrop.Dispose();
                }
            }
            catch (Exception) { }
            backdrop = null;
        }
    }

    void StyleBtn(Button b, string text, int x, int y, int w, int h)
    {
        b.Text = text;
        b.Font = Fonts.Small;
        b.FlatStyle = FlatStyle.Flat;
        b.FlatAppearance.BorderSize = 1;
        b.FlatAppearance.BorderColor = pal.Border;
        b.FlatAppearance.MouseOverBackColor = pal.Sel;
        b.BackColor = pal.RowAlt;
        b.ForeColor = pal.Name;
        b.Cursor = Cursors.Hand;
        b.SetBounds(x, y, w, h);
    }

    void LoadCamerasAndStart()
    {
        ShutdownCamera();
        CameraCapture.ReleaseDevices(devices);
        cbCamera.Items.Clear();

        devices = CameraCapture.ListDevices();
        if (devices.Count == 0)
        {
            cbCamera.Enabled = false;
            errorMessage = "No camera detected.\nConnect a webcam and click Retry.";
            lblStatus.Text = "No camera found.";
            lblStatus.ForeColor = pal.Red;
            preview.Invalidate();
            return;
        }

        cbCamera.Enabled = true;
        loadingDevices = true;
        try
        {
            foreach (CameraDevice d in devices) cbCamera.Items.Add(d);
            cbCamera.SelectedIndex = 0;
        }
        finally
        {
            loadingDevices = false;
        }
        StartSelectedCamera();
    }

    void StartSelectedCamera()
    {
        if (closing) return;
        ShutdownCamera();
        int idx = cbCamera.SelectedIndex;
        if (idx < 0 || idx >= devices.Count) return;

        errorMessage = null;
        lblStatus.Text = "Opening camera...";
        lblStatus.ForeColor = pal.Muted;
        preview.Invalidate();

        try
        {
            capture.Start(devices[idx]);
            lblStatus.Text = "Hold QR in frame (tilt slightly to avoid glare).";
            lblStatus.ForeColor = pal.Muted;
            lastScanUtc = DateTime.UtcNow;
            frameTimer.Start();
        }
        catch (Exception ex)
        {
            errorMessage = "Could not open camera.\nIt may be in use by another app or blocked by Windows privacy settings.\n(" + ex.Message + ")";
            lblStatus.Text = "Failed to open camera.";
            lblStatus.ForeColor = pal.Red;
            preview.Invalidate();
        }
    }

    static string DecodeFrameSmart(Bitmap frame)
    {
        // Try center viewfinder crop first so bright background pixels don't skew thresholding
        int side = (int)(Math.Min(frame.Width, frame.Height) * 0.86);
        if (side >= 80)
        {
            int cx = (frame.Width - side) / 2;
            int cy = (frame.Height - side) / 2;
            Rectangle roi = Rectangle.Intersect(new Rectangle(cx, cy, side, side), new Rectangle(0, 0, frame.Width, frame.Height));
            if (roi.Width >= 80 && roi.Height >= 80)
            {
                using (Bitmap crop = frame.Clone(roi, frame.PixelFormat))
                {
                    string r = QrDecoder.Decode(crop);
                    if (r != null) return r;
                }
            }
        }
        return QrDecoder.Decode(frame);
    }

    void OnFrameTick(object sender, EventArgs e)
    {
        if (closing || found) return;
        Bitmap frame = capture.GrabFrame();
        if (frame == null) return;

        Bitmap old = currentFrame;
        currentFrame = frame;
        if (old != null) old.Dispose();
        preview.Invalidate();

        DateTime now = DateTime.UtcNow;
        if (!decoding && (now - lastScanUtc).TotalMilliseconds >= 160.0)
        {
            lastScanUtc = now;
            decoding = true;
            Bitmap scanCopy = (Bitmap)frame.Clone();
            System.Threading.ThreadPool.QueueUserWorkItem(delegate
            {
                string decoded = null;
                try { decoded = DecodeFrameSmart(scanCopy); }
                catch (Exception) { }
                finally { scanCopy.Dispose(); }

                if (closing || IsDisposed) { decoding = false; return; }
                try
                {
                    BeginInvoke(new MethodInvoker(delegate
                    {
                        decoding = false;
                        if (closing || found || string.IsNullOrEmpty(decoded)) return;
                        found = true;
                        ScannedText = decoded;
                        lblStatus.Text = "QR code detected!";
                        lblStatus.ForeColor = pal.Green;
                        preview.Invalidate();

                        if (doneTimer != null) { doneTimer.Stop(); doneTimer.Dispose(); }
                        doneTimer = new System.Windows.Forms.Timer();
                        doneTimer.Interval = 220;
                        doneTimer.Tick += delegate
                        {
                            if (doneTimer != null)
                            {
                                doneTimer.Stop();
                                doneTimer.Dispose();
                                doneTimer = null;
                            }
                            if (!IsDisposed && !closing) { DialogResult = DialogResult.OK; Close(); }
                        };
                        doneTimer.Start();
                    }));
                }
                catch (InvalidOperationException) { decoding = false; }
            });
        }
    }

    void PaintPreview(object sender, PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.Clear(Color.FromArgb(8, 9, 12));
        int pw = preview.Width, ph = preview.Height;

        if (currentFrame != null)
        {
            float sx = (float)pw / currentFrame.Width;
            float sy = (float)ph / currentFrame.Height;
            float scale = Math.Min(sx, sy);
            int dw = (int)Math.Round(currentFrame.Width * scale);
            int dh = (int)Math.Round(currentFrame.Height * scale);
            int dx = (pw - dw) / 2;
            int dy = (ph - dh) / 2;

            g.InterpolationMode = InterpolationMode.Bilinear;
            if (chkMirror.Checked)
            {
                g.TranslateTransform(dx + dw, dy);
                g.ScaleTransform(-1, 1);
                g.DrawImage(currentFrame, 0, 0, dw, dh);
                g.ResetTransform();
            }
            else
            {
                g.DrawImage(currentFrame, dx, dy, dw, dh);
            }

            // Subtle thin viewfinder reticle sized generously so a mobile screen fits inside
            int box = Math.Min(dw, dh) * 78 / 100;
            int rx = (pw - box) / 2;
            int ry = (ph - box) / 2;
            int arm = Math.Max(22, box / 6);
            Color rc = found ? pal.Green : Color.FromArgb(140, 75, 130, 220);
            using (Pen p = new Pen(rc, 2f))
            {
                p.StartCap = LineCap.Square;
                p.EndCap = LineCap.Square;
                g.DrawLine(p, rx, ry, rx + arm, ry);
                g.DrawLine(p, rx, ry, rx, ry + arm);
                g.DrawLine(p, rx + box, ry, rx + box - arm, ry);
                g.DrawLine(p, rx + box, ry, rx + box, ry + arm);
                g.DrawLine(p, rx, ry + box, rx + arm, ry + box);
                g.DrawLine(p, rx, ry + box, rx, ry + box - arm);
                g.DrawLine(p, rx + box, ry + box, rx + box - arm, ry + box);
                g.DrawLine(p, rx + box, ry + box, rx + box, ry + box - arm);
            }
        }
        else if (!string.IsNullOrEmpty(errorMessage))
        {
            TextRenderer.DrawText(g, errorMessage, Fonts.Body, new Rectangle(24, 24, pw - 48, ph - 48),
                Color.FromArgb(190, 195, 206),
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix);
        }
        else
        {
            TextRenderer.DrawText(g, "Starting camera...", Fonts.Body, new Rectangle(0, 0, pw, ph),
                Color.FromArgb(140, 146, 160),
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
        }

        using (Pen border = new Pen(pal.Border))
            g.DrawRectangle(border, 0, 0, pw - 1, ph - 1);
    }

    void ShutdownCamera()
    {
        frameTimer.Stop();
        capture.Stop();
        if (currentFrame != null) { currentFrame.Dispose(); currentFrame = null; }
    }

    void Shutdown()
    {
        closing = true;
        if (doneTimer != null) { doneTimer.Stop(); doneTimer.Dispose(); doneTimer = null; }
        CloseBackdrop();
        ShutdownCamera();
        CameraCapture.ReleaseDevices(devices);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            Shutdown();
            capture.Dispose();
            frameTimer.Dispose();
        }
        base.Dispose(disposing);
    }
}

// ---------------------------------------------------------------- bulk import dialog

class ImportForm : Form
{
    readonly List<Account> accounts;
    readonly TextBox tbUrls = new TextBox();
    readonly Label lblPreview = new Label();
    readonly Button btnScanScreen = new Button();
    readonly Button btnScanCamera = new Button();
    readonly Button btnScanFile = new Button();
    readonly Button btnPasteQr = new Button();
    readonly Button btnImport = new Button();
    readonly Button btnCancel = new Button();
    Palette pal;
    ImportBatch currentBatch = new ImportBatch();

    public int AddedCount;

    public ImportForm(List<Account> accounts)
    {
        this.accounts = accounts;
        pal = Settings.Dark ? Palette.Dark : Palette.Light;

        Text = "Import from Google Authenticator";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        MinimizeBox = false;
        ShowInTaskbar = false;
        TopMost = true;
        ClientSize = new Size(460, 306);
        BackColor = pal.Bg;

        Label lblHelp = new Label();
        lblHelp.Text = "Scan a QR code to extract its link, or paste otpauth-migration:// / otpauth:// URL(s) below:";
        lblHelp.Font = Fonts.Body;
        lblHelp.ForeColor = pal.Name;
        lblHelp.SetBounds(16, 12, 428, 36);
        Controls.Add(lblHelp);

        StyleSecondaryButton(btnScanScreen, "Scan screen", 16, 52, 101, 28);
        btnScanScreen.Click += delegate { ScanScreenQr(); };
        Controls.Add(btnScanScreen);

        StyleSecondaryButton(btnScanCamera, "Open camera", 125, 52, 101, 28);
        btnScanCamera.Click += delegate { ScanCameraQr(); };
        Controls.Add(btnScanCamera);

        StyleSecondaryButton(btnScanFile, "Image file...", 234, 52, 101, 28);
        btnScanFile.Click += delegate { ScanQrFile(); };
        Controls.Add(btnScanFile);

        StyleSecondaryButton(btnPasteQr, "Paste image", 343, 52, 101, 28);
        btnPasteQr.Click += delegate { ScanClipboardQr(); };
        Controls.Add(btnPasteQr);

        tbUrls.Multiline = true;
        tbUrls.ScrollBars = ScrollBars.Vertical;
        tbUrls.AcceptsReturn = true;
        tbUrls.WordWrap = true;
        tbUrls.Font = Fonts.Body;
        tbUrls.BackColor = pal.Input;
        tbUrls.ForeColor = pal.Text;
        tbUrls.BorderStyle = BorderStyle.FixedSingle;
        tbUrls.SetBounds(16, 88, 428, 130);
        tbUrls.TextChanged += delegate { UpdatePreview(); };
        tbUrls.KeyDown += TbUrls_KeyDown;
        Controls.Add(tbUrls);

        lblPreview.AutoSize = false;
        lblPreview.Font = Fonts.Small;
        lblPreview.ForeColor = pal.Muted;
        lblPreview.SetBounds(16, 226, 428, 24);
        Controls.Add(lblPreview);

        btnImport.Text = "Import";
        btnImport.Font = Fonts.Name;
        btnImport.FlatStyle = FlatStyle.Flat;
        btnImport.FlatAppearance.BorderSize = 0;
        btnImport.BackColor = pal.Blue;
        btnImport.ForeColor = Color.White;
        btnImport.Cursor = Cursors.Hand;
        btnImport.Enabled = false;
        btnImport.SetBounds(274, 258, 82, 32);
        btnImport.Click += delegate { DoImport(); };
        Controls.Add(btnImport);

        StyleSecondaryButton(btnCancel, "Cancel", 364, 258, 80, 32);
        btnCancel.Click += delegate { DialogResult = DialogResult.Cancel; Close(); };
        Controls.Add(btnCancel);

        CancelButton = btnCancel;
        UpdatePreview();
    }

    void StyleSecondaryButton(Button b, string text, int x, int y, int w, int h)
    {
        b.Text = text;
        b.Font = Fonts.Small;
        b.FlatStyle = FlatStyle.Flat;
        b.FlatAppearance.BorderSize = 1;
        b.FlatAppearance.BorderColor = pal.Border;
        b.FlatAppearance.MouseOverBackColor = pal.Sel;
        b.BackColor = pal.RowAlt;
        b.ForeColor = pal.Name;
        b.Cursor = Cursors.Hand;
        b.SetBounds(x, y, w, h);
    }

    void TbUrls_KeyDown(object sender, KeyEventArgs e)
    {
        if (e.Control && e.KeyCode == Keys.V)
        {
            try
            {
                if (!Clipboard.ContainsText() && Clipboard.ContainsImage())
                {
                    e.SuppressKeyPress = true;
                    ScanClipboardQr();
                }
            }
            catch (ExternalException) { }
        }
    }

    void ScanScreenQr()
    {
        Hide();
        Application.DoEvents();
        System.Threading.Thread.Sleep(160);
        Bitmap captured = null;
        try
        {
            using (ScreenSnipForm snip = new ScreenSnipForm())
            {
                if (snip.ShowDialog() == DialogResult.OK && snip.CapturedRegion != null)
                {
                    captured = snip.CapturedRegion;
                    snip.CapturedRegion = null;
                }
            }
        }
        finally
        {
            Show();
            Activate();
        }
        if (captured == null) return;
        using (captured)
            DecodeAndInsertQr(captured, "screen region");
    }

    void ScanCameraQr()
    {
        using (CameraQrForm cam = new CameraQrForm())
        {
            if (cam.ShowDialog(this) == DialogResult.OK && !string.IsNullOrEmpty(cam.ScannedText))
                InsertDecodedText(cam.ScannedText);
        }
    }

    void ScanQrFile()
    {
        using (OpenFileDialog ofd = new OpenFileDialog())
        {
            ofd.Title = "Select QR code image";
            ofd.Filter = "Images (*.png;*.jpg;*.jpeg;*.bmp;*.gif)|*.png;*.jpg;*.jpeg;*.bmp;*.gif|All files (*.*)|*.*";
            if (ofd.ShowDialog(this) != DialogResult.OK) return;
            try
            {
                using (Image img = Image.FromFile(ofd.FileName))
                using (Bitmap bmp = new Bitmap(img))
                    DecodeAndInsertQr(bmp, Path.GetFileName(ofd.FileName));
            }
            catch (Exception)
            {
                SetTemporaryError("Could not read that image file.");
            }
        }
    }

    void ScanClipboardQr()
    {
        try
        {
            if (!Clipboard.ContainsImage())
            {
                SetTemporaryError("No image found on the clipboard.");
                return;
            }
            using (Image img = Clipboard.GetImage())
            {
                if (img == null) { SetTemporaryError("Could not read clipboard image."); return; }
                using (Bitmap bmp = new Bitmap(img))
                    DecodeAndInsertQr(bmp, "clipboard image");
            }
        }
        catch (ExternalException)
        {
            SetTemporaryError("Clipboard is busy. Try again.");
        }
    }

    void DecodeAndInsertQr(Bitmap bmp, string sourceName)
    {
        string decoded = QrDecoder.Decode(bmp);
        if (string.IsNullOrEmpty(decoded))
        {
            SetTemporaryError("No QR code found in " + sourceName + ". Try a tighter crop.");
            return;
        }
        InsertDecodedText(decoded);
    }

    static bool ContainsExactLine(string text, string target)
    {
        if (string.IsNullOrEmpty(text)) return false;
        string[] lines = text.Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
        foreach (string line in lines)
        {
            if (string.Equals(line.Trim(), target, StringComparison.Ordinal)) return true;
        }
        return false;
    }

    void InsertDecodedText(string decoded)
    {
        string clean = decoded.Trim();
        if (string.IsNullOrWhiteSpace(tbUrls.Text))
            tbUrls.Text = clean;
        else if (!ContainsExactLine(tbUrls.Text, clean))
            tbUrls.Text = tbUrls.Text.TrimEnd() + "\r\n" + clean;

        tbUrls.SelectionStart = tbUrls.Text.Length;
        tbUrls.SelectionLength = 0;
        tbUrls.Focus();
        UpdatePreview();
        if (currentBatch.UrlsFound == 0)
        {
            lblPreview.Text = "QR extracted, but it is not an otpauth link.";
            lblPreview.ForeColor = pal.Red;
        }
    }

    void SetTemporaryError(string msg)
    {
        lblPreview.Text = msg;
        lblPreview.ForeColor = pal.Red;
    }

    void UpdatePreview()
    {
        currentBatch = OtpImport.ParseText(tbUrls.Text, accounts);
        if (string.IsNullOrWhiteSpace(tbUrls.Text))
        {
            lblPreview.Text = "Scan a QR code or paste one or more URLs above.";
            lblPreview.ForeColor = pal.Muted;
            btnImport.Enabled = false;
            return;
        }

        if (currentBatch.UrlsFound == 0)
        {
            lblPreview.Text = "No otpauth-migration:// or otpauth:// URLs found.";
            lblPreview.ForeColor = pal.Red;
            btnImport.Enabled = false;
            return;
        }

        List<string> notes = new List<string>();
        if (currentBatch.Duplicates > 0) notes.Add(currentBatch.Duplicates + " duplicate");
        if (currentBatch.Unsupported > 0) notes.Add(currentBatch.Unsupported + " unsupported");
        if (currentBatch.InvalidUrls > 0) notes.Add(currentBatch.InvalidUrls + " invalid");
        string extra = notes.Count > 0 ? " (" + string.Join(", ", notes.ToArray()) + " skipped)" : "";

        if (currentBatch.Ready.Count > 0)
        {
            lblPreview.Text = "Ready to import " + currentBatch.Ready.Count + " account(s)" + extra + ".";
            lblPreview.ForeColor = pal.Green;
            btnImport.Enabled = true;
        }
        else
        {
            lblPreview.Text = "No new accounts to import" + extra + ".";
            lblPreview.ForeColor = pal.Red;
            btnImport.Enabled = false;
        }
    }

    void DoImport()
    {
        if (currentBatch.Ready.Count == 0) return;
        int added = currentBatch.Ready.Count;
        accounts.AddRange(currentBatch.Ready);
        try
        {
            Store.Save(accounts);
        }
        catch (IOException)
        {
            accounts.RemoveRange(accounts.Count - added, added);
            lblPreview.Text = "Could not save accounts to disk.";
            lblPreview.ForeColor = pal.Red;
            return;
        }
        AddedCount = added;
        DialogResult = DialogResult.OK;
        Close();
    }
}

// ---------------------------------------------------------------- export dialog

class ExportForm : Form
{
    readonly List<Account> accounts;
    readonly RadioButton rbMigration = new RadioButton();
    readonly RadioButton rbOtpAuth = new RadioButton();
    readonly TextBox tbOut = new TextBox();
    readonly Label lblStatus = new Label();
    readonly Button btnCopy = new Button();
    readonly Button btnSave = new Button();
    readonly Button btnClose = new Button();
    readonly Palette pal;

    public ExportForm(List<Account> accounts)
    {
        this.accounts = accounts;
        pal = Settings.Dark ? Palette.Dark : Palette.Light;

        Text = "Export Accounts";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        MinimizeBox = false;
        ShowInTaskbar = false;
        TopMost = true;
        ClientSize = new Size(460, 314);
        BackColor = pal.Bg;

        rbMigration.Text = "Google Authenticator link (otpauth-migration://)";
        rbMigration.Font = Fonts.Small;
        rbMigration.ForeColor = pal.Name;
        rbMigration.BackColor = pal.Bg;
        rbMigration.Checked = true;
        rbMigration.SetBounds(16, 12, 428, 22);
        rbMigration.CheckedChanged += delegate { RefreshOutput(); };
        Controls.Add(rbMigration);

        rbOtpAuth.Text = "Standard links (otpauth://totp/..., one per line)";
        rbOtpAuth.Font = Fonts.Small;
        rbOtpAuth.ForeColor = pal.Name;
        rbOtpAuth.BackColor = pal.Bg;
        rbOtpAuth.SetBounds(16, 36, 428, 22);
        rbOtpAuth.CheckedChanged += delegate { RefreshOutput(); };
        Controls.Add(rbOtpAuth);

        tbOut.Multiline = true;
        tbOut.ReadOnly = true;
        tbOut.ScrollBars = ScrollBars.Vertical;
        tbOut.WordWrap = true;
        tbOut.Font = new Font("Consolas", 12f, FontStyle.Regular, GraphicsUnit.Pixel);
        tbOut.BackColor = pal.Input;
        tbOut.ForeColor = pal.Text;
        tbOut.BorderStyle = BorderStyle.FixedSingle;
        tbOut.SetBounds(16, 66, 428, 152);
        Controls.Add(tbOut);

        lblStatus.AutoSize = false;
        lblStatus.Font = Fonts.Small;
        lblStatus.ForeColor = pal.Muted;
        lblStatus.SetBounds(16, 226, 428, 24);
        Controls.Add(lblStatus);

        btnCopy.Text = "Copy";
        btnCopy.Font = Fonts.Name;
        btnCopy.FlatStyle = FlatStyle.Flat;
        btnCopy.FlatAppearance.BorderSize = 0;
        btnCopy.BackColor = pal.Blue;
        btnCopy.ForeColor = Color.White;
        btnCopy.Cursor = Cursors.Hand;
        btnCopy.SetBounds(164, 262, 82, 32);
        btnCopy.Click += delegate { CopyOutput(); };
        Controls.Add(btnCopy);

        btnSave.Text = "Save file...";
        btnSave.Font = Fonts.Name;
        btnSave.FlatStyle = FlatStyle.Flat;
        btnSave.FlatAppearance.BorderSize = 1;
        btnSave.FlatAppearance.BorderColor = pal.Border;
        btnSave.FlatAppearance.MouseOverBackColor = pal.Sel;
        btnSave.BackColor = pal.RowAlt;
        btnSave.ForeColor = pal.Name;
        btnSave.Cursor = Cursors.Hand;
        btnSave.SetBounds(254, 262, 102, 32);
        btnSave.Click += delegate { SaveOutput(); };
        Controls.Add(btnSave);

        btnClose.Text = "Close";
        btnClose.Font = Fonts.Name;
        btnClose.FlatStyle = FlatStyle.Flat;
        btnClose.FlatAppearance.BorderSize = 1;
        btnClose.FlatAppearance.BorderColor = pal.Border;
        btnClose.FlatAppearance.MouseOverBackColor = pal.Sel;
        btnClose.BackColor = pal.RowAlt;
        btnClose.ForeColor = pal.Name;
        btnClose.Cursor = Cursors.Hand;
        btnClose.SetBounds(364, 262, 80, 32);
        btnClose.Click += delegate { Close(); };
        Controls.Add(btnClose);

        CancelButton = btnClose;
        RefreshOutput();
    }

    void RefreshOutput()
    {
        int n = OtpExport.CountExportable(accounts);
        if (n == 0)
        {
            tbOut.Text = "";
            btnCopy.Enabled = false;
            btnSave.Enabled = false;
            lblStatus.Text = "No valid accounts to export.";
            lblStatus.ForeColor = pal.Muted;
            return;
        }
        tbOut.Text = rbMigration.Checked ? OtpExport.ToMigrationUrl(accounts) : OtpExport.ToOtpAuthUrls(accounts);
        btnCopy.Enabled = true;
        btnSave.Enabled = true;
        lblStatus.Text = "Exporting " + n + " account(s). Contains unencrypted secrets — keep private.";
        lblStatus.ForeColor = pal.Muted;
    }

    void CopyOutput()
    {
        if (string.IsNullOrEmpty(tbOut.Text)) return;
        SafeClipboard.SetSensitive(tbOut.Text, 60);
        lblStatus.Text = "Copied export link(s) to clipboard (auto-clears in 60s).";
        lblStatus.ForeColor = pal.Green;
    }

    void SaveOutput()
    {
        if (string.IsNullOrEmpty(tbOut.Text)) return;
        using (SaveFileDialog sfd = new SaveFileDialog())
        {
            sfd.Title = "Save exported 2FA links";
            sfd.Filter = "Text files (*.txt)|*.txt|All files (*.*)|*.*";
            sfd.FileName = rbMigration.Checked ? "totp-migration-link.txt" : "totp-otpauth-links.txt";
            if (sfd.ShowDialog(this) != DialogResult.OK) return;
            try
            {
                File.WriteAllText(sfd.FileName, tbOut.Text, Encoding.UTF8);
                lblStatus.Text = "Saved to " + Path.GetFileName(sfd.FileName);
                lblStatus.ForeColor = pal.Green;
            }
            catch (IOException)
            {
                lblStatus.Text = "Could not save file.";
                lblStatus.ForeColor = pal.Red;
            }
        }
    }
}

// ---------------------------------------------------------------- customizable shortcut dialog

class ShortcutForm : Form
{
    readonly TextBox tbCombo = new TextBox();
    readonly Label lblHint = new Label();
    readonly Button btnReset = new Button();
    readonly Button btnClear = new Button();
    readonly Button btnSave = new Button();
    readonly Button btnCancel = new Button();
    readonly Palette pal;
    readonly Win32.LowLevelKeyboardProc captureProc;
    IntPtr captureHook = IntPtr.Zero;
    bool capturing;

    public ShortcutSpec ResultSpec;

    public ShortcutForm(ShortcutSpec current)
    {
        pal = Settings.Dark ? Palette.Dark : Palette.Light;
        ResultSpec = new ShortcutSpec
        {
            Win = current.Win, Ctrl = current.Ctrl, Alt = current.Alt, Shift = current.Shift, Key = current.Key
        };
        captureProc = CaptureCallback;

        Text = "Open Shortcut";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        MinimizeBox = false;
        ShowInTaskbar = false;
        TopMost = true;
        ClientSize = new Size(360, 176);
        BackColor = pal.Bg;

        Label lbl = new Label();
        lbl.Text = "Click the box and press your shortcut (e.g. Win+T, Ctrl+Alt+2):";
        lbl.Font = Fonts.Body;
        lbl.ForeColor = pal.Name;
        lbl.SetBounds(16, 14, 328, 36);
        Controls.Add(lbl);

        tbCombo.ReadOnly = true;
        tbCombo.TextAlign = HorizontalAlignment.Center;
        tbCombo.Font = Fonts.Name;
        tbCombo.BackColor = pal.Input;
        tbCombo.ForeColor = pal.Text;
        tbCombo.BorderStyle = BorderStyle.FixedSingle;
        tbCombo.Cursor = Cursors.Hand;
        tbCombo.SetBounds(16, 56, 328, 30);
        tbCombo.Enter += delegate { StartCapture(); };
        tbCombo.Leave += delegate { StopCapture(); };
        Controls.Add(tbCombo);

        lblHint.AutoSize = false;
        lblHint.Font = Fonts.Small;
        lblHint.ForeColor = pal.Muted;
        lblHint.SetBounds(16, 94, 328, 22);
        Controls.Add(lblHint);

        StyleSecondary(btnReset, "Default", 16, 128, 72, 30);
        btnReset.Click += delegate
        {
            ResultSpec = ShortcutSpec.Parse(Settings.DefaultShortcut);
            UpdateDisplay();
        };
        Controls.Add(btnReset);

        StyleSecondary(btnClear, "Disable", 94, 128, 72, 30);
        btnClear.Click += delegate
        {
            ResultSpec = new ShortcutSpec();
            UpdateDisplay();
        };
        Controls.Add(btnClear);

        btnSave.Text = "Save";
        btnSave.Font = Fonts.Name;
        btnSave.FlatStyle = FlatStyle.Flat;
        btnSave.FlatAppearance.BorderSize = 0;
        btnSave.BackColor = pal.Blue;
        btnSave.ForeColor = Color.White;
        btnSave.Cursor = Cursors.Hand;
        btnSave.SetBounds(184, 128, 76, 30);
        btnSave.Click += delegate { StopCapture(); DialogResult = DialogResult.OK; Close(); };
        Controls.Add(btnSave);

        StyleSecondary(btnCancel, "Cancel", 266, 128, 78, 30);
        btnCancel.Click += delegate { StopCapture(); DialogResult = DialogResult.Cancel; Close(); };
        Controls.Add(btnCancel);

        CancelButton = btnCancel;
        FormClosed += delegate { StopCapture(); };
        UpdateDisplay();
    }

    void StyleSecondary(Button b, string text, int x, int y, int w, int h)
    {
        b.Text = text;
        b.Font = Fonts.Small;
        b.FlatStyle = FlatStyle.Flat;
        b.FlatAppearance.BorderSize = 1;
        b.FlatAppearance.BorderColor = pal.Border;
        b.FlatAppearance.MouseOverBackColor = pal.Sel;
        b.BackColor = pal.RowAlt;
        b.ForeColor = pal.Name;
        b.Cursor = Cursors.Hand;
        b.SetBounds(x, y, w, h);
    }

    void UpdateDisplay()
    {
        if (ResultSpec.IsValid)
        {
            tbCombo.Text = ResultSpec.ToString().Replace("+", " + ");
            lblHint.Text = capturing ? "Listening... press a new combination." : "Click the box to change it.";
            lblHint.ForeColor = capturing ? pal.Blue : pal.Muted;
        }
        else
        {
            tbCombo.Text = "(disabled)";
            lblHint.Text = capturing ? "Listening... press a key combination." : "No global shortcut active.";
            lblHint.ForeColor = capturing ? pal.Blue : pal.Muted;
        }
    }

    void StartCapture()
    {
        if (capturing) return;
        capturing = true;
        IntPtr hMod = Win32.GetModuleHandle(null);
        captureHook = Win32.SetWindowsHookEx(Win32.WH_KEYBOARD_LL, captureProc, hMod, 0);
        UpdateDisplay();
    }

    void StopCapture()
    {
        capturing = false;
        if (captureHook != IntPtr.Zero)
        {
            Win32.UnhookWindowsHookEx(captureHook);
            captureHook = IntPtr.Zero;
        }
        if (!IsDisposed) UpdateDisplay();
    }

    IntPtr CaptureCallback(int nCode, IntPtr wParam, IntPtr lParam)
    {
        if (nCode >= 0 && capturing)
        {
            int msg = wParam.ToInt32();
            if (msg == Win32.WM_KEYDOWN || msg == Win32.WM_SYSKEYDOWN)
            {
                Win32.KBDLLHOOKSTRUCT kb = (Win32.KBDLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(Win32.KBDLLHOOKSTRUCT));
                if ((kb.flags & Win32.LLKHF_INJECTED) == 0)
                {
                    Keys key = (Keys)kb.vkCode;
                    if (!ShortcutSpec.IsModifierKey(key))
                    {
                        bool w, c, a, s;
                        Win32.GetModifiers(out w, out c, out a, out s);
                        if (key == Keys.Escape && !w && !c && !a && !s)
                        {
                            BeginInvoke(new MethodInvoker(delegate { btnSave.Focus(); }));
                            return (IntPtr)1;
                        }
                        ShortcutSpec candidate = new ShortcutSpec { Win = w, Ctrl = c, Alt = a, Shift = s, Key = key };
                        if (candidate.IsValid)
                        {
                            if (w) Win32.MaskWinKey();
                            BeginInvoke(new MethodInvoker(delegate
                            {
                                ResultSpec = candidate;
                                UpdateDisplay();
                            }));
                            return (IntPtr)1;
                        }
                        else
                        {
                            BeginInvoke(new MethodInvoker(delegate
                            {
                                lblHint.Text = "Include Win, Ctrl, Alt, or Shift (or use F1-F24).";
                                lblHint.ForeColor = pal.Red;
                            }));
                            return (IntPtr)1;
                        }
                    }
                }
            }
        }
        return Win32.CallNextHookEx(captureHook, nCode, wParam, lParam);
    }
}

// ---------------------------------------------------------------- auto-update (GitHub Releases + SHA-256 verification)

class UpdateInfo
{
    public Version RemoteVersion;
    public string Tag;
    public string DownloadUrl;
    public string ChecksumsUrl;
    public string FileName;
    public long SizeBytes;
    public string ReleaseNotes;
    public string SourceLabel;
    public bool IsInstaller;
}

static class MiniJson
{
    public static object Parse(string json)
    {
        if (string.IsNullOrEmpty(json)) return null;
        int idx = 0;
        SkipWs(json, ref idx);
        return ParseValue(json, ref idx, 0);
    }

    static void SkipWs(string s, ref int i)
    {
        while (i < s.Length && (s[i] == ' ' || s[i] == '\t' || s[i] == '\r' || s[i] == '\n')) i++;
    }

    static object ParseValue(string s, ref int i, int depth)
    {
        if (depth > 32) throw new FormatException("JSON nesting too deep");
        SkipWs(s, ref i);
        if (i >= s.Length) return null;
        char c = s[i];
        if (c == '{') return ParseObject(s, ref i, depth + 1);
        if (c == '[') return ParseArray(s, ref i, depth + 1);
        if (c == '"') return ParseString(s, ref i);
        if (c == 't' && MatchLit(s, ref i, "true")) return true;
        if (c == 'f' && MatchLit(s, ref i, "false")) return false;
        if (c == 'n' && MatchLit(s, ref i, "null")) return null;
        return ParseNumber(s, ref i);
    }

    static bool MatchLit(string s, ref int i, string lit)
    {
        if (i + lit.Length <= s.Length && string.Compare(s, i, lit, 0, lit.Length, StringComparison.Ordinal) == 0)
        {
            i += lit.Length;
            return true;
        }
        return false;
    }

    static Dictionary<string, object> ParseObject(string s, ref int i, int depth)
    {
        Dictionary<string, object> map = new Dictionary<string, object>(StringComparer.Ordinal);
        i++; // '{'
        SkipWs(s, ref i);
        if (i < s.Length && s[i] == '}') { i++; return map; }
        while (i < s.Length)
        {
            SkipWs(s, ref i);
            if (i >= s.Length || s[i] != '"') break;
            string key = ParseString(s, ref i);
            SkipWs(s, ref i);
            if (i >= s.Length || s[i] != ':') break;
            i++;
            object val = ParseValue(s, ref i, depth);
            map[key] = val;
            SkipWs(s, ref i);
            if (i < s.Length && s[i] == ',') { i++; continue; }
            if (i < s.Length && s[i] == '}') { i++; break; }
            break;
        }
        return map;
    }

    static List<object> ParseArray(string s, ref int i, int depth)
    {
        List<object> list = new List<object>();
        i++; // '['
        SkipWs(s, ref i);
        if (i < s.Length && s[i] == ']') { i++; return list; }
        while (i < s.Length)
        {
            list.Add(ParseValue(s, ref i, depth));
            SkipWs(s, ref i);
            if (i < s.Length && s[i] == ',') { i++; continue; }
            if (i < s.Length && s[i] == ']') { i++; break; }
            break;
        }
        return list;
    }

    static string ParseString(string s, ref int i)
    {
        StringBuilder sb = new StringBuilder();
        i++; // '"'
        while (i < s.Length)
        {
            char c = s[i++];
            if (c == '"') return sb.ToString();
            if (c == '\\' && i < s.Length)
            {
                char n = s[i++];
                if (n == '"') sb.Append('"');
                else if (n == '\\') sb.Append('\\');
                else if (n == '/') sb.Append('/');
                else if (n == 'n') sb.Append('\n');
                else if (n == 'r') sb.Append('\r');
                else if (n == 't') sb.Append('\t');
                else if (n == 'b') sb.Append('\b');
                else if (n == 'f') sb.Append('\f');
                else if (n == 'u' && i + 4 <= s.Length)
                {
                    string hex = s.Substring(i, 4);
                    int code;
                    if (int.TryParse(hex, System.Globalization.NumberStyles.HexNumber, null, out code))
                    {
                        sb.Append((char)code);
                        i += 4;
                    }
                    else sb.Append("\\u");
                }
                else sb.Append(n);
            }
            else sb.Append(c);
        }
        return sb.ToString();
    }

    static object ParseNumber(string s, ref int i)
    {
        int start = i;
        while (i < s.Length && "0123456789+-.eE".IndexOf(s[i]) >= 0) i++;
        if (i == start) { i++; return null; }
        string tok = s.Substring(start, i - start);
        long lv;
        if (long.TryParse(tok, System.Globalization.NumberStyles.Integer, System.Globalization.CultureInfo.InvariantCulture, out lv))
            return lv;
        double dv;
        if (double.TryParse(tok, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out dv))
            return dv;
        return null;
    }

    public static string GetString(Dictionary<string, object> d, string key)
    {
        object v;
        if (d != null && d.TryGetValue(key, out v) && v is string) return (string)v;
        return null;
    }

    public static bool GetBool(Dictionary<string, object> d, string key)
    {
        object v;
        if (d != null && d.TryGetValue(key, out v) && v is bool) return (bool)v;
        return false;
    }

    public static long GetLong(Dictionary<string, object> d, string key)
    {
        object v;
        if (d != null && d.TryGetValue(key, out v))
        {
            if (v is long) return (long)v;
            if (v is double) return (long)(double)v;
        }
        return 0;
    }
}

static class Updater
{
    public const string RepoOwner = "gitmibrahim";
    public const string RepoName = "totp-codes-tray";
    const string LatestReleaseApi = "https://api.github.com/repos/" + RepoOwner + "/" + RepoName + "/releases/latest";
    const string ReleasesListApi = "https://api.github.com/repos/" + RepoOwner + "/" + RepoName + "/releases?per_page=30";
    const string UserAgent = "TOTP-Codes-Tray-Updater";

    static readonly string[] AllowedHosts = new string[]
    {
        "github.com",
        "api.github.com",
        "codeload.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com"
    };

    static Updater()
    {
        try
        {
            // Enable TLS 1.2 (3072) for GitHub on .NET Framework 4.x
            ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072;
        }
        catch (NotSupportedException) { }
    }

    public static bool IsAllowedHttpsUrl(string url)
    {
        Uri uri;
        if (string.IsNullOrEmpty(url) || !Uri.TryCreate(url, UriKind.Absolute, out uri)) return false;
        if (!string.Equals(uri.Scheme, "https", StringComparison.OrdinalIgnoreCase)) return false;
        string host = uri.Host ?? "";
        for (int i = 0; i < AllowedHosts.Length; i++)
        {
            if (string.Equals(host, AllowedHosts[i], StringComparison.OrdinalIgnoreCase)) return true;
        }
        return false;
    }

    public static Version CurrentVersion()
    {
        Version v = Assembly.GetExecutingAssembly().GetName().Version;
        if (v == null) return new Version(1, 0, 0, 0);
        return NormalizeVersion(v);
    }

    public static Version NormalizeVersion(Version v)
    {
        return new Version(
            Math.Max(0, v.Major),
            Math.Max(0, v.Minor),
            Math.Max(0, v.Build),
            Math.Max(0, v.Revision));
    }

    public static string FormatVersion(Version v)
    {
        if (v == null) return "v1.0.0";
        if (v.Revision > 0) return "v" + v.Major + "." + v.Minor + "." + v.Build + "." + v.Revision;
        return "v" + v.Major + "." + v.Minor + "." + Math.Max(0, v.Build);
    }

    public static Version ParseVersion(string text)
    {
        if (string.IsNullOrWhiteSpace(text)) return null;
        string s = text.Trim();
        if (s.StartsWith("v", StringComparison.OrdinalIgnoreCase)) s = s.Substring(1).Trim();
        Match m = Regex.Match(s, @"^\d+\.\d+(?:\.\d+)?(?:\.\d+)?");
        if (!m.Success) return null;
        try { return NormalizeVersion(new Version(m.Value)); }
        catch (ArgumentException) { return null; }
        catch (FormatException) { return null; }
    }

    static HttpWebRequest CreateRequest(string url, int timeoutMs)
    {
        if (!IsAllowedHttpsUrl(url))
            throw new InvalidOperationException("Refusing untrusted update URL.");
        HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
        req.UserAgent = UserAgent;
        req.Timeout = timeoutMs;
        req.ReadWriteTimeout = timeoutMs;
        req.AllowAutoRedirect = false; // validated manually per hop
        return req;
    }

    static HttpWebResponse GetResponseValidated(string url, int timeoutMs)
    {
        string cur = url;
        for (int hop = 0; hop < 6; hop++)
        {
            HttpWebRequest req = CreateRequest(cur, timeoutMs);
            HttpWebResponse resp = (HttpWebResponse)req.GetResponse();
            int code = (int)resp.StatusCode;
            if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308)
            {
                string loc = resp.Headers["Location"];
                resp.Close();
                if (string.IsNullOrEmpty(loc))
                    throw new InvalidOperationException("Redirect missing Location header.");
                Uri nextUri;
                if (!Uri.TryCreate(new Uri(cur), loc, out nextUri) || !IsAllowedHttpsUrl(nextUri.AbsoluteUri))
                    throw new InvalidOperationException("Refusing redirect to untrusted URL.");
                cur = nextUri.AbsoluteUri;
                continue;
            }
            return resp;
        }
        throw new InvalidOperationException("Too many redirects while contacting GitHub.");
    }

    static string FetchText(string url, out int statusCode)
    {
        statusCode = 0;
        try
        {
            using (HttpWebResponse resp = GetResponseValidated(url, 12000))
            {
                statusCode = (int)resp.StatusCode;
                using (StreamReader sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                    return sr.ReadToEnd();
            }
        }
        catch (WebException ex)
        {
            HttpWebResponse resp = ex.Response as HttpWebResponse;
            if (resp != null) statusCode = (int)resp.StatusCode;
            throw;
        }
    }

    public static UpdateInfo CheckForUpdate()
    {
        Version current = CurrentVersion();
        int status = 0;
        try
        {
            string json = FetchText(LatestReleaseApi, out status);
            UpdateInfo rel = ParseReleaseJson(json);
            if (rel != null && rel.RemoteVersion != null && !string.IsNullOrEmpty(rel.DownloadUrl))
                return rel.RemoteVersion > current ? rel : null;

            // Latest release may be platform-specific (e.g. Linux-only .deb with no .exe asset).
            int listStatus = 0;
            string listJson = FetchText(ReleasesListApi, out listStatus);
            UpdateInfo best = ParseLatestWindowsReleaseFromList(listJson);
            if (best != null && best.RemoteVersion != null && !string.IsNullOrEmpty(best.DownloadUrl))
                return best.RemoteVersion > current ? best : null;
        }
        catch (WebException)
        {
            if (status == 404) return null;
            throw;
        }
        return null;
    }

    public static UpdateInfo ParseLatestWindowsReleaseFromList(string json)
    {
        List<object> arr = null;
        try { arr = MiniJson.Parse(json) as List<object>; }
        catch (FormatException) { return null; }
        if (arr == null) return null;

        UpdateInfo best = null;
        foreach (object item in arr)
        {
            Dictionary<string, object> obj = item as Dictionary<string, object>;
            if (obj == null) continue;
            if (MiniJson.GetBool(obj, "draft") || MiniJson.GetBool(obj, "prerelease"))
                continue;
            UpdateInfo candidate = ParseReleaseObject(obj);
            if (candidate == null || candidate.RemoteVersion == null || string.IsNullOrEmpty(candidate.DownloadUrl))
                continue;
            if (best == null || candidate.RemoteVersion > best.RemoteVersion)
                best = candidate;
        }
        return best;
    }

    public static UpdateInfo ParseReleaseJson(string json)
    {
        Dictionary<string, object> obj = null;
        try { obj = MiniJson.Parse(json) as Dictionary<string, object>; }
        catch (FormatException) { return null; }
        return ParseReleaseObject(obj);
    }

    static UpdateInfo ParseReleaseObject(Dictionary<string, object> obj)
    {
        if (obj == null) return null;
        if (MiniJson.GetBool(obj, "draft") || MiniJson.GetBool(obj, "prerelease")) return null;

        string tag = MiniJson.GetString(obj, "tag_name");
        Version ver = ParseVersion(tag);
        if (ver == null) return null;

        string body = MiniJson.GetString(obj, "body") ?? "";
        object assetsObj;
        List<object> assets = (obj.TryGetValue("assets", out assetsObj) ? assetsObj as List<object> : null);
        if (assets == null) return null;

        string bestUrl = null;
        string bestName = null;
        long bestSize = 0;
        bool bestIsSetup = false;
        string checksumsUrl = null;

        foreach (object aItem in assets)
        {
            Dictionary<string, object> asset = aItem as Dictionary<string, object>;
            if (asset == null) continue;
            string name = MiniJson.GetString(asset, "name");
            string url = MiniJson.GetString(asset, "browser_download_url");
            long size = MiniJson.GetLong(asset, "size");
            if (string.IsNullOrEmpty(name) || string.IsNullOrEmpty(url)) continue;
            if (!IsAllowedHttpsUrl(url)) continue;

            if (string.Equals(name, "SHA256SUMS.txt", StringComparison.OrdinalIgnoreCase))
            {
                checksumsUrl = url;
                continue;
            }
            if (!name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)) continue;

            bool isSetup = name.IndexOf("setup", StringComparison.OrdinalIgnoreCase) >= 0;
            if (bestUrl == null || (isSetup && !bestIsSetup))
            {
                bestUrl = url;
                bestName = Path.GetFileName(name);
                bestSize = size;
                bestIsSetup = isSetup;
            }
        }

        if (bestUrl == null) return null;

        UpdateInfo info = new UpdateInfo();
        info.RemoteVersion = ver;
        info.Tag = string.IsNullOrEmpty(tag) ? FormatVersion(ver) : tag;
        info.DownloadUrl = bestUrl;
        info.ChecksumsUrl = checksumsUrl;
        info.FileName = bestName;
        info.SizeBytes = bestSize;
        info.IsInstaller = bestIsSetup;
        info.ReleaseNotes = body.Trim();
        info.SourceLabel = "GitHub Release";
        return info;
    }

    static string ComputeSha256Hex(string path)
    {
        using (SHA256 sha = SHA256.Create())
        using (FileStream fs = File.OpenRead(path))
        {
            byte[] hash = sha.ComputeHash(fs);
            StringBuilder sb = new StringBuilder(hash.Length * 2);
            for (int i = 0; i < hash.Length; i++)
                sb.Append(hash[i].ToString("x2"));
            return sb.ToString();
        }
    }

    static string FindExpectedSha256(string sumsText, string fileName)
    {
        if (string.IsNullOrEmpty(sumsText) || string.IsNullOrEmpty(fileName)) return null;
        string[] lines = sumsText.Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
        foreach (string raw in lines)
        {
            string line = raw.Trim();
            Match m = Regex.Match(line, @"^([0-9a-fA-F]{64})\s+\*?(.+)$");
            if (!m.Success) continue;
            string listedName = Path.GetFileName(m.Groups[2].Value.Trim());
            if (string.Equals(listedName, fileName, StringComparison.OrdinalIgnoreCase))
                return m.Groups[1].Value.ToLowerInvariant();
        }
        return null;
    }

    static bool FixedTimeEqualsAscii(string a, string b)
    {
        if (a == null || b == null || a.Length != b.Length) return false;
        int diff = 0;
        for (int i = 0; i < a.Length; i++) diff |= a[i] ^ b[i];
        return diff == 0;
    }

    public static bool IsValidPeFile(string path)
    {
        try
        {
            FileInfo fi = new FileInfo(path);
            if (!fi.Exists || fi.Length < 10240) return false;
            using (FileStream fs = File.OpenRead(path))
            {
                int b0 = fs.ReadByte();
                int b1 = fs.ReadByte();
                return b0 == 'M' && b1 == 'Z';
            }
        }
        catch (IOException) { return false; }
    }

    public static string DownloadFile(UpdateInfo info, string destPath, Action<long, long> onProgress, Func<bool> isCancelled)
    {
        if (!IsAllowedHttpsUrl(info.DownloadUrl))
            throw new InvalidOperationException("Refusing untrusted update URL.");
        if (string.IsNullOrEmpty(info.ChecksumsUrl) || !IsAllowedHttpsUrl(info.ChecksumsUrl))
            throw new InvalidOperationException("Release is missing SHA256SUMS.txt; refusing unverified update.");

        int sumsStatus;
        string sumsText = FetchText(info.ChecksumsUrl, out sumsStatus);
        string expectedHash = FindExpectedSha256(sumsText, info.FileName);
        if (string.IsNullOrEmpty(expectedHash))
            throw new InvalidDataException("SHA256SUMS.txt does not contain a checksum for " + info.FileName + ".");

        using (HttpWebResponse resp = GetResponseValidated(info.DownloadUrl, 30000))
        {
            long total = resp.ContentLength > 0 ? resp.ContentLength : info.SizeBytes;
            long downloaded = 0;
            byte[] buf = new byte[16384];
            using (Stream input = resp.GetResponseStream())
            using (FileStream output = new FileStream(destPath, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                int read;
                while ((read = input.Read(buf, 0, buf.Length)) > 0)
                {
                    if (isCancelled != null && isCancelled())
                        throw new OperationCanceledException("Download cancelled.");
                    output.Write(buf, 0, read);
                    downloaded += read;
                    if (onProgress != null) onProgress(downloaded, total);
                }
            }
        }

        if (!IsValidPeFile(destPath))
        {
            try { File.Delete(destPath); } catch (IOException) { }
            throw new InvalidDataException("Downloaded file is not a valid Windows executable.");
        }

        string actualHash = ComputeSha256Hex(destPath);
        if (!FixedTimeEqualsAscii(actualHash, expectedHash))
        {
            try { File.Delete(destPath); } catch (IOException) { }
            throw new InvalidDataException("SHA-256 checksum verification failed for downloaded update.");
        }
        return destPath;
    }

    public static void LaunchInstallerAndExit(string tempExePath, bool isInstaller, Action exitApp)
    {
        string currentExe = Application.ExecutablePath;
        string tempDir = Path.GetDirectoryName(tempExePath);

        // Pass all paths via environment variables (no string interpolation into shell/batch syntax),
        // safely supporting Unicode paths and metacharacters (&, ^, %, !, spaces, quotes).
        string psCommand = isInstaller
            ? "Start-Sleep -Seconds 1; " +
              "$p = Start-Process -FilePath $env:TOTP_UPD_TEMP -ArgumentList @('/SILENT','/NORESTART') -Wait -PassThru; " +
              "Remove-Item -LiteralPath $env:TOTP_UPD_DIR -Recurse -Force -ErrorAction SilentlyContinue; " +
              "if (Test-Path -LiteralPath $env:TOTP_UPD_CUR) { Start-Process -FilePath $env:TOTP_UPD_CUR }"
            : "Start-Sleep -Seconds 1; " +
              "Copy-Item -LiteralPath $env:TOTP_UPD_TEMP -Destination $env:TOTP_UPD_CUR -Force; " +
              "Remove-Item -LiteralPath $env:TOTP_UPD_DIR -Recurse -Force -ErrorAction SilentlyContinue; " +
              "Start-Process -FilePath $env:TOTP_UPD_CUR";

        ProcessStartInfo psi = new ProcessStartInfo();
        psi.FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe");
        psi.Arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -Command \"" + psCommand + "\"";
        psi.CreateNoWindow = true;
        psi.WindowStyle = ProcessWindowStyle.Hidden;
        psi.UseShellExecute = false;
        psi.EnvironmentVariables["TOTP_UPD_TEMP"] = tempExePath;
        psi.EnvironmentVariables["TOTP_UPD_CUR"] = currentExe;
        psi.EnvironmentVariables["TOTP_UPD_DIR"] = tempDir ?? "";
        Process.Start(psi);

        if (exitApp != null) exitApp();
    }
}

class UpdateForm : Form
{
    readonly UpdateInfo info;
    readonly Action onBeforeInstallExit;
    readonly TextBox tbNotes = new TextBox();
    readonly ProgressBar progress = new ProgressBar();
    readonly Label lblStatus = new Label();
    readonly Button btnInstall = new Button();
    readonly Button btnClose = new Button();
    readonly Palette pal;

    volatile bool cancelRequested;
    bool downloading;
    string tempFile;

    public UpdateForm(UpdateInfo info, Action onBeforeInstallExit)
    {
        this.info = info;
        this.onBeforeInstallExit = onBeforeInstallExit;
        pal = Settings.Dark ? Palette.Dark : Palette.Light;

        Text = "Update Available";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        MinimizeBox = false;
        ShowInTaskbar = false;
        TopMost = true;
        ClientSize = new Size(440, 268);
        BackColor = pal.Bg;

        string curText = Updater.FormatVersion(Updater.CurrentVersion());
        string newText = Updater.FormatVersion(info.RemoteVersion);

        Label lblTitle = new Label();
        lblTitle.Text = "A new version is available: " + curText + " -> " + newText;
        lblTitle.Font = Fonts.Name;
        lblTitle.ForeColor = pal.Name;
        lblTitle.SetBounds(16, 14, 408, 24);
        Controls.Add(lblTitle);

        Label lblMeta = new Label();
        string sizeStr = info.SizeBytes > 0 ? ("  •  " + (info.SizeBytes / 1048576.0).ToString("0.0") + " MB") : "";
        lblMeta.Text = "Source: " + info.SourceLabel + "  •  " + info.FileName + sizeStr;
        lblMeta.Font = Fonts.Small;
        lblMeta.ForeColor = pal.Muted;
        lblMeta.SetBounds(16, 38, 408, 20);
        Controls.Add(lblMeta);

        tbNotes.Multiline = true;
        tbNotes.ReadOnly = true;
        tbNotes.ScrollBars = ScrollBars.Vertical;
        tbNotes.WordWrap = true;
        tbNotes.Font = Fonts.Body;
        tbNotes.BackColor = pal.Input;
        tbNotes.ForeColor = pal.Text;
        tbNotes.BorderStyle = BorderStyle.FixedSingle;
        tbNotes.Text = string.IsNullOrWhiteSpace(info.ReleaseNotes)
            ? "Release notes were not provided for this update."
            : info.ReleaseNotes.Replace("\r\n", "\n").Replace("\n", "\r\n");
        tbNotes.SetBounds(16, 64, 408, 108);
        Controls.Add(tbNotes);

        progress.Minimum = 0;
        progress.Maximum = 100;
        progress.Value = 0;
        progress.SetBounds(16, 182, 408, 16);
        progress.Visible = false;
        Controls.Add(progress);

        lblStatus.AutoSize = false;
        lblStatus.Font = Fonts.Small;
        lblStatus.ForeColor = pal.Muted;
        lblStatus.Text = "Click Download & Install to upgrade and restart automatically.";
        lblStatus.SetBounds(16, 202, 408, 20);
        Controls.Add(lblStatus);

        btnInstall.Text = "Download && Install";
        btnInstall.Font = Fonts.Name;
        btnInstall.FlatStyle = FlatStyle.Flat;
        btnInstall.FlatAppearance.BorderSize = 0;
        btnInstall.BackColor = pal.Blue;
        btnInstall.ForeColor = Color.White;
        btnInstall.Cursor = Cursors.Hand;
        btnInstall.TabIndex = 0;
        btnInstall.SetBounds(190, 226, 148, 30);
        btnInstall.Click += delegate { StartDownloadAndInstall(); };
        Controls.Add(btnInstall);

        btnClose.Text = "Later";
        btnClose.Font = Fonts.Name;
        btnClose.FlatStyle = FlatStyle.Flat;
        btnClose.FlatAppearance.BorderSize = 1;
        btnClose.FlatAppearance.BorderColor = pal.Border;
        btnClose.FlatAppearance.MouseOverBackColor = pal.Sel;
        btnClose.BackColor = pal.RowAlt;
        btnClose.ForeColor = pal.Name;
        btnClose.Cursor = Cursors.Hand;
        btnClose.TabIndex = 1;
        btnClose.SetBounds(346, 226, 78, 30);
        btnClose.Click += delegate
        {
            if (downloading) cancelRequested = true;
            else Close();
        };
        Controls.Add(btnClose);

        AcceptButton = btnInstall;
        CancelButton = btnClose;
        Shown += delegate { btnInstall.Focus(); };
        FormClosing += delegate { cancelRequested = true; };
    }

    void StartDownloadAndInstall()
    {
        if (downloading) return;
        downloading = true;
        cancelRequested = false;
        btnInstall.Enabled = false;
        btnClose.Text = "Cancel";
        progress.Value = 0;
        progress.Style = info.SizeBytes > 0 ? ProgressBarStyle.Blocks : ProgressBarStyle.Marquee;
        progress.Visible = true;
        lblStatus.Text = "Downloading " + info.FileName + "...";
        lblStatus.ForeColor = pal.Muted;

        string tempDir = Path.Combine(Path.GetTempPath(), "totp-codes-tray-update-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tempDir);
        tempFile = Path.Combine(tempDir, info.IsInstaller ? "update-setup.exe" : "update.exe");
        string targetPath = tempFile;
        string targetDir = tempDir;

        System.Threading.ThreadPool.QueueUserWorkItem(delegate
        {
            Exception err = null;
            try
            {
                Updater.DownloadFile(info, targetPath, delegate(long got, long total)
                {
                    if (IsDisposed || cancelRequested) return;
                    try
                    {
                        BeginInvoke(new MethodInvoker(delegate
                        {
                            if (IsDisposed) return;
                            if (total > 0)
                            {
                                progress.Style = ProgressBarStyle.Blocks;
                                int pct = (int)Math.Min(100, Math.Max(0, got * 100 / total));
                                progress.Value = pct;
                                lblStatus.Text = "Downloading... " + pct + "% (" +
                                    (got / 1048576.0).ToString("0.0") + " / " + (total / 1048576.0).ToString("0.0") + " MB)";
                            }
                            else
                            {
                                lblStatus.Text = "Downloading... " + (got / 1048576.0).ToString("0.0") + " MB";
                            }
                        }));
                    }
                    catch (InvalidOperationException) { }
                }, delegate { return cancelRequested; });
            }
            catch (Exception ex)
            {
                err = ex;
            }

            if (IsDisposed) return;
            try
            {
                BeginInvoke(new MethodInvoker(delegate
                {
                    if (IsDisposed) return;
                    downloading = false;
                    if (err is OperationCanceledException || cancelRequested)
                    {
                        try { if (Directory.Exists(targetDir)) Directory.Delete(targetDir, true); } catch (IOException) { }
                        progress.Visible = false;
                        btnInstall.Enabled = true;
                        btnClose.Text = "Later";
                        lblStatus.Text = "Download cancelled.";
                        lblStatus.ForeColor = pal.Muted;
                        return;
                    }
                    if (err != null)
                    {
                        try { if (Directory.Exists(targetDir)) Directory.Delete(targetDir, true); } catch (IOException) { }
                        progress.Visible = false;
                        btnInstall.Enabled = true;
                        btnClose.Text = "Later";
                        lblStatus.Text = "Update failed: " + err.Message;
                        lblStatus.ForeColor = pal.Red;
                        return;
                    }

                    progress.Style = ProgressBarStyle.Blocks;
                    progress.Value = 100;
                    lblStatus.Text = "Installing update and restarting...";
                    lblStatus.ForeColor = pal.Green;
                    try
                    {
                        Updater.LaunchInstallerAndExit(targetPath, info.IsInstaller, onBeforeInstallExit);
                    }
                    catch (Exception ex)
                    {
                        try { if (Directory.Exists(targetDir)) Directory.Delete(targetDir, true); } catch (IOException) { }
                        progress.Visible = false;
                        btnInstall.Enabled = true;
                        btnClose.Text = "Later";
                        lblStatus.Text = "Could not launch installer: " + ex.Message;
                        lblStatus.ForeColor = pal.Red;
                    }
                }));
            }
            catch (InvalidOperationException) { }
        });
    }
}

// ---------------------------------------------------------------- tray application

class TrayApp : ApplicationContext
{
    readonly NotifyIcon tray = new NotifyIcon();
    readonly List<Account> accounts;
    readonly PopupForm popup;
    readonly HotKeyManager hotKey;
    readonly System.Windows.Forms.Timer updateTimer = new System.Windows.Forms.Timer();
    readonly System.Windows.Forms.Timer copyIconTimer = new System.Windows.Forms.Timer();
    const double CopyIconDurationSec = 3.0;
    const double CopyIconHoldFrac = 0.35;
    const int CopyIconFrames = 48;
    Icon[] trayFadeIcons;
    DateTime copyAnimStart = DateTime.MinValue;
    int lastCopyFrame = -1;
    ToolStripMenuItem shortcutMenuItem;
    ToolStripMenuItem updateMenuItem;
    ImportForm activeImport;
    CameraQrForm activeCamera;
    ExportForm activeExport;
    ShortcutForm activeShortcut;
    UpdateForm activeUpdate;
    UpdateInfo availableUpdate;
    bool checkingUpdate;
    bool updateBalloonShown;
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
        accounts = Store.Load();
        int imported = 0;
        if (firstStore)
            imported += Store.Import(accounts, Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".totp"));
        if (importDir != null) imported += Store.Import(accounts, importDir);
        if (imported > 0) Store.Save(accounts);

        popup = new PopupForm(accounts);
        popup.ImportRequested += OpenImportDialog;
        popup.ExportRequested += OpenExportDialog;
        popup.CameraScanRequested += OpenQuickCameraScan;
        popup.UpdateRequested += delegate { if (availableUpdate != null) OpenUpdateDialog(availableUpdate); };
        popup.AccountCopied += ShowCopiedFeedback;
        IntPtr warm = popup.Handle;             // create the window now so the first click/hotkey is instant
        GC.KeepAlive(warm);

        hotKey = new HotKeyManager(popup.Handle);
        popup.HotKeyPressed += delegate { popup.TogglePopup(); };
        hotKey.Apply(ShortcutSpec.Parse(Settings.Shortcut));

        lightTaskbar = Art.TaskbarIsLight();
        trayFadeIcons = Art.TrayIconFrames(lightTaskbar, CopyIconFrames, CopyIconHoldFrac);
        tray.Icon = trayFadeIcons[0];
        copyIconTimer.Interval = 50;
        copyIconTimer.Tick += OnCopyIconTick;
        SystemEvents.UserPreferenceChanged += OnPreferenceChanged;
        tray.ContextMenuStrip = BuildMenu();
        UpdateShortcutLabels();
        tray.MouseUp += OnTrayMouseUp;
        tray.BalloonTipClicked += delegate
        {
            if (updateBalloonShown && availableUpdate != null) OpenUpdateDialog(availableUpdate);
        };
        tray.Visible = true;

        // Starting the app a second time just opens the popup of the copy that is already running
        System.Threading.ThreadPool.RegisterWaitForSingleObject(showEvent,
            delegate(object state, bool timedOut)
            {
                try { popup.BeginInvoke(new MethodInvoker(popup.ShowPopup)); }
                catch (InvalidOperationException) { }
            }, null, System.Threading.Timeout.Infinite, false);

        string tipHint = hotKey.Current.IsValid ? (" or press " + hotKey.Current.ToString()) : "";
        if (Store.LoadError != null)
            tray.ShowBalloonTip(5000, "TOTP Codes Tray", "Could not read accounts.dat (" + Store.LoadError + "). Saving is paused to protect existing data.", ToolTipIcon.Warning);
        else if (Store.UnreadableLines.Count > 0)
            tray.ShowBalloonTip(5000, "TOTP Codes Tray", Store.UnreadableLines.Count + " saved entry(ies) could not be decrypted and will be preserved untouched.", ToolTipIcon.Warning);
        else if (imported > 0)
            tray.ShowBalloonTip(3000, "TOTP Codes Tray", "Imported " + imported + " account(s). Click the icon" + tipHint + ".", ToolTipIcon.Info);
        else if (firstRun)
            tray.ShowBalloonTip(3000, "TOTP Codes Tray", "Running. Click the icon" + tipHint + " to see your codes.", ToolTipIcon.Info);

        // Check for updates 15s after startup, then every 12 hours
        updateTimer.Interval = 15000;
        updateTimer.Tick += delegate
        {
            updateTimer.Interval = 12 * 60 * 60 * 1000;
            CheckForUpdatesAsync(false);
        };
        updateTimer.Start();
    }

    void UpdateShortcutLabels()
    {
        string sc = hotKey.Current.IsValid ? hotKey.Current.ToString() : "Disabled";
        if (shortcutMenuItem != null)
            shortcutMenuItem.Text = "Shortcut (" + sc + ")...";
        string text = hotKey.Current.IsValid ? ("TOTP Codes Tray (" + sc + ")") : "TOTP Codes Tray";
        tray.Text = text.Length <= 63 ? text : text.Substring(0, 63);
    }

    void UpdateMenuLabel()
    {
        if (updateMenuItem == null) return;
        if (availableUpdate != null)
            updateMenuItem.Text = "Install update (" + Updater.FormatVersion(availableUpdate.RemoteVersion) + ")...";
        else
            updateMenuItem.Text = "Check for updates...";
    }

    ContextMenuStrip BuildMenu()
    {
        ContextMenuStrip m = new ContextMenuStrip();
        m.Items.Add("Open codes", null, delegate { popup.ShowPopup(); });
        m.Items.Add("Import accounts (URL / QR)...", null, delegate { OpenImportDialog(); });
        m.Items.Add("Export accounts...", null, delegate { OpenExportDialog(); });

        shortcutMenuItem = new ToolStripMenuItem("Shortcut...", null, delegate { OpenShortcutDialog(); });
        m.Items.Add(shortcutMenuItem);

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

        updateMenuItem = new ToolStripMenuItem("Check for updates...", null, delegate
        {
            if (availableUpdate != null) OpenUpdateDialog(availableUpdate);
            else CheckForUpdatesAsync(true);
        });
        m.Items.Add(updateMenuItem);

        m.Items.Add(new ToolStripSeparator());
        m.Items.Add("Exit", null, delegate { ExitApp(); });
        return m;
    }

    void ShowCopiedFeedback(string accountName)
    {
        if (trayFadeIcons == null || trayFadeIcons.Length < 2) return;
        copyAnimStart = DateTime.UtcNow;
        lastCopyFrame = 1;
        tray.Icon = trayFadeIcons[1];
        string text = "Copied " + accountName;
        tray.Text = text.Length <= 63 ? text : text.Substring(0, 63);
        copyIconTimer.Stop();
        copyIconTimer.Start();
    }

    void OnCopyIconTick(object sender, EventArgs e)
    {
        if (trayFadeIcons == null || trayFadeIcons.Length < 2)
        {
            copyIconTimer.Stop();
            return;
        }
        double t = (DateTime.UtcNow - copyAnimStart).TotalSeconds / CopyIconDurationSec;
        if (t >= 1.0)
        {
            copyIconTimer.Stop();
            lastCopyFrame = -1;
            tray.Icon = trayFadeIcons[0];
            UpdateShortcutLabels();
            return;
        }
        int idx = 1 + (int)(t * CopyIconFrames);
        if (idx < 1) idx = 1;
        if (idx > CopyIconFrames) idx = CopyIconFrames;
        if (idx != lastCopyFrame)
        {
            lastCopyFrame = idx;
            tray.Icon = trayFadeIcons[idx];
        }
    }

    void ExitApp()
    {
        copyIconTimer.Stop();
        copyIconTimer.Dispose();
        updateTimer.Stop();
        updateTimer.Dispose();
        hotKey.Dispose();
        SystemEvents.UserPreferenceChanged -= OnPreferenceChanged;
        tray.Visible = false;
        tray.Dispose();
        if (trayFadeIcons != null)
        {
            for (int i = 0; i < trayFadeIcons.Length; i++)
                if (trayFadeIcons[i] != null) trayFadeIcons[i].Dispose();
            trayFadeIcons = null;
        }
        ExitThread();
    }

    void CheckForUpdatesAsync(bool manual)
    {
        if (checkingUpdate) return;
        checkingUpdate = true;
        if (manual && updateMenuItem != null) updateMenuItem.Text = "Checking for updates...";

        System.Threading.ThreadPool.QueueUserWorkItem(delegate
        {
            UpdateInfo info = null;
            Exception err = null;
            try { info = Updater.CheckForUpdate(); }
            catch (Exception ex) { err = ex; }

            try
            {
                popup.BeginInvoke(new MethodInvoker(delegate
                {
                    checkingUpdate = false;
                    if (info != null)
                    {
                        bool isNewAlert = (availableUpdate == null || availableUpdate.RemoteVersion != info.RemoteVersion);
                        availableUpdate = info;
                        UpdateMenuLabel();
                        popup.SetUpdateAvailable(info.RemoteVersion);
                        if (manual)
                        {
                            OpenUpdateDialog(info);
                        }
                        else if (isNewAlert)
                        {
                            updateBalloonShown = true;
                            tray.ShowBalloonTip(5000, "TOTP Codes Tray Update",
                                "Version " + Updater.FormatVersion(info.RemoteVersion) + " is available. Click here to download and install.",
                                ToolTipIcon.Info);
                        }
                    }
                    else
                    {
                        UpdateMenuLabel();
                        if (manual)
                        {
                            string cur = Updater.FormatVersion(Updater.CurrentVersion());
                            if (err != null)
                                MessageBox.Show("Could not check for updates right now.\n\n" + err.Message,
                                    "TOTP Codes Tray", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                            else
                                MessageBox.Show("You are up to date (" + cur + ").",
                                    "TOTP Codes Tray", MessageBoxButtons.OK, MessageBoxIcon.Information);
                        }
                    }
                }));
            }
            catch (InvalidOperationException) { checkingUpdate = false; }
        });
    }

    void OpenUpdateDialog(UpdateInfo info)
    {
        updateBalloonShown = false;
        if (activeUpdate != null && !activeUpdate.IsDisposed)
        {
            activeUpdate.Activate();
            return;
        }
        using (UpdateForm dlg = new UpdateForm(info, ExitApp))
        {
            activeUpdate = dlg;
            dlg.ShowDialog();
            activeUpdate = null;
        }
    }

    void OpenImportDialog()
    {
        if (activeImport != null && !activeImport.IsDisposed)
        {
            activeImport.Activate();
            return;
        }
        using (ImportForm dlg = new ImportForm(accounts))
        {
            activeImport = dlg;
            DialogResult res = dlg.ShowDialog();
            activeImport = null;
            if (res == DialogResult.OK && dlg.AddedCount > 0)
                popup.RefreshAfterImport(dlg.AddedCount);
        }
    }

    void OpenQuickCameraScan()
    {
        if (activeCamera != null && !activeCamera.IsDisposed)
        {
            activeCamera.Activate();
            return;
        }
        string scanned = null;
        DialogResult res;
        using (CameraQrForm cam = new CameraQrForm())
        {
            activeCamera = cam;
            res = cam.ShowDialog();
            scanned = cam.ScannedText;
            activeCamera = null;
        }
        if (res != DialogResult.OK || string.IsNullOrEmpty(scanned))
        {
            popup.ShowPopup();
            return;
        }
        ImportBatch batch = OtpImport.ParseText(scanned, accounts);
        if (batch.Ready.Count > 0)
        {
            int added = batch.Ready.Count;
            accounts.AddRange(batch.Ready);
            try { Store.Save(accounts); }
            catch (IOException)
            {
                accounts.RemoveRange(accounts.Count - added, added);
                popup.ShowStatusMessage("Could not save account", true);
                return;
            }
            popup.RefreshAfterQuickScan(added, added == 1 ? batch.Ready[0].Name : null);
        }
        else if (batch.UrlsFound == 0)
        {
            popup.ShowStatusMessage("QR is not an otpauth link", true);
        }
        else if (batch.Duplicates > 0)
        {
            popup.ShowStatusMessage("Account already exists", true);
        }
        else
        {
            popup.ShowStatusMessage("Invalid or unsupported QR code", true);
        }
    }

    void OpenExportDialog()
    {
        if (activeExport != null && !activeExport.IsDisposed)
        {
            activeExport.Activate();
            return;
        }
        using (ExportForm dlg = new ExportForm(accounts))
        {
            activeExport = dlg;
            dlg.ShowDialog();
            activeExport = null;
        }
    }

    void OpenShortcutDialog()
    {
        if (activeShortcut != null && !activeShortcut.IsDisposed)
        {
            activeShortcut.Activate();
            return;
        }
        hotKey.Pause();
        try
        {
            using (ShortcutForm dlg = new ShortcutForm(hotKey.Current))
            {
                activeShortcut = dlg;
                DialogResult res = dlg.ShowDialog();
                activeShortcut = null;
                if (res == DialogResult.OK)
                {
                    Settings.Shortcut = dlg.ResultSpec.ToString();
                    Settings.Save();
                    hotKey.Apply(dlg.ResultSpec);
                    UpdateShortcutLabels();
                }
            }
        }
        finally
        {
            hotKey.Resume();
        }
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
        Icon[] oldFrames = trayFadeIcons;
        trayFadeIcons = Art.TrayIconFrames(light, CopyIconFrames, CopyIconHoldFrac);
        tray.Icon = (lastCopyFrame >= 0 && lastCopyFrame < trayFadeIcons.Length)
            ? trayFadeIcons[lastCopyFrame]
            : trayFadeIcons[0];
        if (oldFrames != null)
        {
            for (int i = 0; i < oldFrames.Length; i++)
                if (oldFrames[i] != null) oldFrames[i].Dispose();
        }
    }

    // Left-click toggles the popup. Ignore the click that just closed it by taking focus away.
    void OnTrayMouseUp(object sender, MouseEventArgs e)
    {
        if (e.Button != MouseButtons.Left) return;
        if (popup.Visible) popup.HidePopup(false);
        else if ((DateTime.UtcNow - popup.LastHideUtc).TotalMilliseconds > 300.0) popup.ShowPopup();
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
