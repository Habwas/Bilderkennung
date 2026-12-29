// Liest Programmdateien nur als Daten. Kein fremder Code wird ausgeführt. C# 5, damit Windows PowerShell 5.1 es übersetzen kann.
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Diagnostics;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace AddisonLesen
{
    public class Datei
    {
        public string Pfad, Name, Endung, Firma = "", Version = "", Was = ""; public long Groesse; public bool Eigen;
    }

    // Arbeitet mit mehreren Fäden im Hintergrund. Hängt eine Datei im Netz, läuft der Rest weiter und das Programm wartet nicht darauf.
    public class Arbeit<T>
    {
        readonly ConcurrentQueue<T> offen = new ConcurrentQueue<T>(); int rest; volatile bool stopp; Action<T> tun;
        readonly ConcurrentDictionary<int, string> gerade = new ConcurrentDictionary<int, string>();
        public int Erledigt; public ConcurrentQueue<string> Probleme = new ConcurrentQueue<string>();
        public bool Fertig { get { return Thread.VolatileRead(ref rest) == 0; } }
        public bool Gestoppt { get { return stopp; } }
        public string[] Gerade { get { return gerade.Values.ToArray(); } }
        public void Dazu(T x) { Interlocked.Increment(ref rest); offen.Enqueue(x); }
        public void Stopp() { stopp = true; }
        public void Start(int faeden, Action<T> was)
        {
            tun = was;
            for (int i = 0; i < faeden; i++) { var f = new Thread(Lauf, 4 << 20); f.IsBackground = true; f.Start(); }
        }
        void Lauf()
        {
            int ich = Thread.CurrentThread.ManagedThreadId;
            while (!stopp && !Fertig)
            {
                T x; if (!offen.TryDequeue(out x)) { Thread.Sleep(10); continue; }
                gerade[ich] = x is Datei ? ((Datei)(object)x).Pfad : x.ToString();
                try { tun(x); } catch (Exception f) { Probleme.Enqueue(gerade[ich] + ": " + f.Message); }
                string weg; gerade.TryRemove(ich, out weg);
                Interlocked.Increment(ref Erledigt); Interlocked.Decrement(ref rest);
            }
        }
    }

    public class Auflister
    {
        public Arbeit<string> Lauf = new Arbeit<string>(); public ConcurrentQueue<Datei> Dateien = new ConcurrentQueue<Datei>();
        public int Anzahl, Uebersprungen; readonly ConcurrentDictionary<string, int> tiefen = new ConcurrentDictionary<string, int>();
        public void Start(string[] ordner, string daten, string programm, int maxTiefe, int maxJeOrdner, int faeden)
        {
            var rd = new Regex(daten, RegexOptions.Compiled); var rp = new Regex(programm, RegexOptions.Compiled);
            foreach (var o in ordner) { tiefen[o] = 0; Lauf.Dazu(o); }
            Lauf.Start(faeden, o =>
            {
                int tiefe = tiefen[o], n = 0;
                foreach (var f in new DirectoryInfo(o).EnumerateFileSystemInfos())
                {
                    if (Lauf.Gestoppt) return;
                    if (++n > maxJeOrdner) { Lauf.Probleme.Enqueue("Nur die ersten " + maxJeOrdner + " Einträge gelesen: " + o); return; }
                    if ((f.Attributes & FileAttributes.Directory) != 0)
                    {
                        if ((f.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                        if (rd.IsMatch(f.Name)) { Interlocked.Increment(ref Uebersprungen); continue; }
                        if (tiefe < maxTiefe) { tiefen[f.FullName] = tiefe + 1; Lauf.Dazu(f.FullName); }
                    }
                    else if (rp.IsMatch(f.Name))
                    {
                        Dateien.Enqueue(new Datei { Pfad = f.FullName, Name = f.Name, Endung = f.Extension.ToLowerInvariant(), Groesse = ((FileInfo)f).Length });
                        Interlocked.Increment(ref Anzahl);
                    }
                }
            });
        }
    }

    public static class Parallel2
    {
        public static Arbeit<Datei> Versionen(Datei[] dateien, int faeden)
        {
            var a = new Arbeit<Datei>(); foreach (var d in dateien) a.Dazu(d);
            a.Start(faeden, d =>
            {
                var v = FileVersionInfo.GetVersionInfo(d.Pfad);
                d.Version = (v.FileVersion ?? "").Trim(); d.Was = (v.FileDescription ?? "").Trim(); d.Firma = (v.CompanyName ?? "").Trim();
            });
            return a;
        }

        public static Arbeit<Datei> Texte(Datei[] dateien, int faeden, ConcurrentDictionary<string, List<string>> ergebnis)
        {
            var a = new Arbeit<Datei>(); foreach (var d in dateien) a.Dazu(d);
            a.Start(faeden, d => { ergebnis[d.Pfad] = Zeichenketten.Suchen(d.Pfad, d.Endung == ".exe"); });
            return a;
        }
    }

    public static class Typbibliothek
    {
        [DllImport("oleaut32.dll", CharSet = CharSet.Unicode)]
        static extern int LoadTypeLibEx(string datei, int regkind, out ITypeLib lib);

        // null = Datei enthält keine Typbibliothek
        public static List<string> Lesen(string datei)
        {
            ITypeLib lib;
            if (LoadTypeLibEx(datei, 2 /* REGKIND_NONE: nichts registrieren */, out lib) != 0 || lib == null) return null;
            var aus = new List<string>();
            string name, doku, hilfe; int kontext;
            lib.GetDocumentation(-1, out name, out doku, out kontext, out hilfe);
            IntPtr p; lib.GetLibAttr(out p);
            var la = (System.Runtime.InteropServices.ComTypes.TYPELIBATTR)Marshal.PtrToStructure(p, typeof(System.Runtime.InteropServices.ComTypes.TYPELIBATTR));
            lib.ReleaseTLibAttr(p);
            aus.Add(string.Format("BIBLIOTHEK {0} \"{1}\" {{{2}}} Version {3}.{4} {5}", name, doku, la.guid, la.wMajorVerNum, la.wMinorVerNum, la.syskind));
            int n = lib.GetTypeInfoCount();
            for (int i = 0; i < n; i++)
            {
                try { ITypeInfo ti; lib.GetTypeInfo(i, out ti); Typ(ti, aus); }
                catch (Exception f) { aus.Add("  (Typ " + i + " nicht lesbar: " + f.Message + ")"); }
            }
            return aus;
        }

        static string Name(ITypeInfo ti, int id, out string doku)
        {
            string name, hilfe; int k;
            ti.GetDocumentation(id, out name, out doku, out k, out hilfe);
            return name;
        }

        static void Typ(ITypeInfo ti, List<string> aus)
        {
            string doku; string name = Name(ti, -1, out doku);
            IntPtr p; ti.GetTypeAttr(out p);
            var ta = (System.Runtime.InteropServices.ComTypes.TYPEATTR)Marshal.PtrToStructure(p, typeof(System.Runtime.InteropServices.ComTypes.TYPEATTR));
            ti.ReleaseTypeAttr(p);
            aus.Add("");
            aus.Add(string.Format("{0} {1} {{{2}}} [{3}]{4}", ta.typekind.ToString().Replace("TKIND_", ""), name, ta.guid, ta.wTypeFlags.ToString().Replace("TYPEFLAG_F", ""), string.IsNullOrEmpty(doku) ? "" : "  // " + doku));
            if (ta.typekind == System.Runtime.InteropServices.ComTypes.TYPEKIND.TKIND_ALIAS) aus.Add("  = " + Art(ti, ta.tdescAlias, 0));
            for (int i = 0; i < ta.cImplTypes; i++)
            {
                try
                {
                    int href; ti.GetRefTypeOfImplType(i, out href);
                    ITypeInfo r; ti.GetRefTypeInfo(href, out r);
                    System.Runtime.InteropServices.ComTypes.IMPLTYPEFLAGS fl; ti.GetImplTypeFlags(i, out fl);
                    string d; aus.Add("  " + (ta.typekind == System.Runtime.InteropServices.ComTypes.TYPEKIND.TKIND_COCLASS ? "Schnittstelle " : "erbt von ") + Name(r, -1, out d) + ((int)fl != 0 ? " [" + fl.ToString().Replace("IMPLTYPEFLAG_F", "") + "]" : ""));
                }
                catch (Exception f) { aus.Add("  (Verweis nicht lesbar: " + f.Message + ")"); }
            }
            for (int i = 0; i < ta.cFuncs; i++)
            {
                try { Funktion(ti, i, aus); } catch (Exception f) { aus.Add("  (Funktion " + i + " nicht lesbar: " + f.Message + ")"); }
            }
            for (int i = 0; i < ta.cVars; i++)
            {
                try { Variable(ti, i, aus); } catch (Exception f) { aus.Add("  (Feld " + i + " nicht lesbar: " + f.Message + ")"); }
            }
        }

        static void Funktion(ITypeInfo ti, int i, List<string> aus)
        {
            IntPtr p; ti.GetFuncDesc(i, out p);
            try
            {
                var fd = (System.Runtime.InteropServices.ComTypes.FUNCDESC)Marshal.PtrToStructure(p, typeof(System.Runtime.InteropServices.ComTypes.FUNCDESC));
                if ((fd.wFuncFlags & 1) != 0 && (fd.memid >= 0x60000000 && fd.memid < 0x60020000)) return; // IUnknown und IDispatch
                string doku; Name(ti, fd.memid, out doku);
                var namen = new string[fd.cParams + 1]; int anzahl;
                ti.GetNames(fd.memid, namen, namen.Length, out anzahl);
                int g = Marshal.SizeOf(typeof(System.Runtime.InteropServices.ComTypes.ELEMDESC));
                var teile = new List<string>();
                for (int k = 0; k < fd.cParams; k++)
                {
                    var ed = (System.Runtime.InteropServices.ComTypes.ELEMDESC)Marshal.PtrToStructure(new IntPtr(fd.lprgelemdescParam.ToInt64() + (long)k * g), typeof(System.Runtime.InteropServices.ComTypes.ELEMDESC));
                    var pf = ed.desc.paramdesc.wParamFlags;
                    string fl = pf == 0 ? "" : "[" + pf.ToString().Replace("PARAMFLAG_F", "").ToLower() + "] ";
                    string vor = "";
                    if (((int)pf & 0x20) != 0 && ed.desc.paramdesc.lpVarValue != IntPtr.Zero)
                        try { vor = " = " + (Marshal.GetObjectForNativeVariant(new IntPtr(ed.desc.paramdesc.lpVarValue.ToInt64() + 8)) ?? "null"); } catch { }
                    teile.Add(fl + Art(ti, ed.tdesc, 0) + " " + (k + 1 < anzahl && namen[k + 1] != null ? namen[k + 1] : "wert") + vor);
                }
                string art = fd.invkind == System.Runtime.InteropServices.ComTypes.INVOKEKIND.INVOKE_FUNC ? "" : fd.invkind == System.Runtime.InteropServices.ComTypes.INVOKEKIND.INVOKE_PROPERTYGET ? "get " : "set ";
                aus.Add(string.Format("  #{0} {1}{2} {3}({4}){5}{6}", fd.memid, art, Art(ti, fd.elemdescFunc.tdesc, 0), namen[0], string.Join(", ", teile.ToArray()),
                    (fd.wFuncFlags & 0x40) != 0 ? " [hidden]" : "", string.IsNullOrEmpty(doku) ? "" : "  // " + doku));
            }
            finally { ti.ReleaseFuncDesc(p); }
        }

        static void Variable(ITypeInfo ti, int i, List<string> aus)
        {
            IntPtr p; ti.GetVarDesc(i, out p);
            try
            {
                var vd = (System.Runtime.InteropServices.ComTypes.VARDESC)Marshal.PtrToStructure(p, typeof(System.Runtime.InteropServices.ComTypes.VARDESC));
                string doku; string name = Name(ti, vd.memid, out doku);
                string wert = "";
                if (vd.varkind == System.Runtime.InteropServices.ComTypes.VARKIND.VAR_CONST) wert = " = " + Marshal.GetObjectForNativeVariant(vd.desc.lpvarValue);
                aus.Add("  " + Art(ti, vd.elemdescVar.tdesc, 0) + " " + name + wert + (string.IsNullOrEmpty(doku) ? "" : "  // " + doku));
            }
            finally { ti.ReleaseVarDesc(p); }
        }

        static string Art(ITypeInfo ti, System.Runtime.InteropServices.ComTypes.TYPEDESC td, int tiefe)
        {
            if (tiefe > 8) return "?";
            int vt = td.vt & 0xFFF;
            if (vt == 26 || vt == 27)
            {
                string innen = Art(ti, (System.Runtime.InteropServices.ComTypes.TYPEDESC)Marshal.PtrToStructure(td.lpValue, typeof(System.Runtime.InteropServices.ComTypes.TYPEDESC)), tiefe + 1);
                return vt == 26 ? innen + "*" : "SAFEARRAY(" + innen + ")";
            }
            if (vt == 28) return Art(ti, (System.Runtime.InteropServices.ComTypes.TYPEDESC)Marshal.PtrToStructure(td.lpValue, typeof(System.Runtime.InteropServices.ComTypes.TYPEDESC)), tiefe + 1) + "[]";
            if (vt == 29)
                try { ITypeInfo r; ti.GetRefTypeInfo(unchecked((int)(td.lpValue.ToInt64() & 0xFFFFFFFF)), out r); string d; return Name(r, -1, out d); }
                catch { return "?"; }
            return ((VarEnum)vt).ToString().Replace("VT_", "");
        }
    }

    public class PE
    {
        public string Bauart = "?"; public bool DotNet; public int Verziert; public List<string> Exporte = new List<string>();

        public static PE Lesen(string datei)
        {
            var e = new PE();
            using (var s = new FileStream(datei, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (var r = new BinaryReader(s))
            {
                if (s.Length < 256 || r.ReadUInt16() != 0x5A4D) return null;
                s.Position = 0x3C; long pe = r.ReadUInt32();
                if (pe + 0x110 > s.Length) return null;
                s.Position = pe; if (r.ReadUInt32() != 0x4550) return null;
                int m = r.ReadUInt16(); int abschnitte = r.ReadUInt16();
                e.Bauart = m == 0x14C ? "32-Bit" : m == 0x8664 ? "64-Bit" : m == 0xAA64 ? "ARM64" : m.ToString("X");
                s.Position = pe + 20; int optGroesse = r.ReadUInt16();
                long opt = pe + 24; s.Position = opt; bool plus = r.ReadUInt16() == 0x20B;
                long verz = opt + (plus ? 112 : 96);
                s.Position = verz; uint expRva = r.ReadUInt32();
                s.Position = verz + 14 * 8; e.DotNet = r.ReadUInt32() != 0;
                var teile = new List<uint[]>();
                for (int i = 0; i < abschnitte; i++)
                {
                    s.Position = opt + optGroesse + i * 40 + 8;
                    uint vs = r.ReadUInt32(), va = r.ReadUInt32(), rs = r.ReadUInt32(), ra = r.ReadUInt32();
                    teile.Add(new[] { va, Math.Max(vs, rs), ra });
                }
                Func<uint, long> wo = rva => { foreach (var t in teile) if (rva >= t[0] && rva < (ulong)t[0] + t[1]) return (long)rva - t[0] + t[2]; return -1; };
                long ex = expRva == 0 ? -1 : wo(expRva);
                if (ex < 0) return e;
                s.Position = ex + 24; uint n = r.ReadUInt32(); r.ReadUInt32(); long liste = wo(r.ReadUInt32());
                if (liste < 0) return e;
                for (uint i = 0; i < n && i < 100000; i++)
                {
                    s.Position = liste + i * 4; long q = wo(r.ReadUInt32());
                    if (q < 0) continue;
                    s.Position = q; var sb = new StringBuilder(); int b;
                    while ((b = s.ReadByte()) > 0 && sb.Length < 300) sb.Append((char)b);
                    if (sb.Length > 0 && sb[0] == '?') e.Verziert++; else e.Exporte.Add(sb.ToString());
                }
            }
            return e;
        }
    }

    public static class Zeichenketten
    {
        static readonly Regex Url = new Regex(@"(?i)\b(?:https?|wss?|net\.tcp|net\.pipe)://[a-z0-9{][a-z0-9.\-{}]*(?::\d+)?(?:/[\w.~%/\-{}$]*)?", RegexOptions.Compiled);
        static readonly Regex Weg = new Regex(@"^/?(?:api|rest|odata|services?|v\d)/[\w.~/\-{}]{3,120}$", RegexOptions.Compiled | RegexOptions.IgnoreCase);
        static readonly Regex Schalter = new Regex(@"^(?:--?|/)[A-Za-z][A-Za-z_-]{2,24}[:=]?$", RegexOptions.Compiled);
        static readonly Regex Prog = new Regex(@"^(?:abasic|afibu|akost|akanz|akanzlei|alohn|addison\w*)\.[A-Za-z]\w{3,60}(?:\.\d+)?$", RegexOptions.Compiled | RegexOptions.IgnoreCase);

        // Treffer als "URL …", "PFAD …", "SCHALTER …", "PROGID …"
        public static List<string> Suchen(string datei, bool schalter)
        {
            var f = new HashSet<string>();
            var ascii = new StringBuilder(); var w0 = new StringBuilder(); var w1 = new StringBuilder();
            using (var s = new FileStream(datei, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete, 1 << 20))
            {
                var puffer = new byte[1 << 20]; int n; int vorher = -1; bool gerade = false;
                while ((n = s.Read(puffer, 0, puffer.Length)) > 0)
                    for (int i = 0; i < n; i++)
                    {
                        int b = puffer[i];
                        if (b >= 32 && b < 127 && ascii.Length < 4000) ascii.Append((char)b); else Fertig(ascii, f, false);
                        // UTF-16: Paare (Zeichen, 0), einmal ab geraden und einmal ab ungeraden Stellen
                        if (vorher >= 0)
                        {
                            var w = gerade ? w0 : w1;
                            if (b == 0 && vorher >= 32 && vorher < 127 && w.Length < 4000) w.Append((char)vorher); else Fertig(w, f, schalter);
                        }
                        vorher = b; gerade = !gerade;
                    }
            }
            Fertig(ascii, f, false); Fertig(w0, f, schalter); Fertig(w1, f, schalter);
            var l = f.ToList(); l.Sort(StringComparer.OrdinalIgnoreCase); return l;
        }

        static void Fertig(StringBuilder sb, HashSet<string> f, bool schalter)
        {
            if (sb.Length == 0) return;
            if (sb.Length >= 4)
            {
                string t = sb.ToString();
                if (t.Contains("://")) foreach (Match m in Url.Matches(t)) f.Add("URL " + m.Value);
                if (t.IndexOf('/') >= 0 && Weg.IsMatch(t)) f.Add("PFAD " + t);
                if (schalter && (t[0] == '/' || t[0] == '-') && Schalter.IsMatch(t)) f.Add("SCHALTER " + t);
                if (t.IndexOf('.') > 0 && t.Length < 100 && Prog.IsMatch(t) && !t.EndsWith(".dll", StringComparison.OrdinalIgnoreCase) && !t.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)) f.Add("PROGID " + t);
            }
            sb.Length = 0;
        }
    }

    public static class DotNet
    {
        static readonly Regex Wichtig = new Regex("(?i)(Route|Http(Get|Post|Put|Delete|Patch)|OperationContract|ServiceContract|WebInvoke|WebGet|WebMethod|ComVisible|ProgId|Guid|DllImport|Obsolete|Authorize)Attribute$");
        static readonly List<string> ordner = new List<string>();
        static bool bereit;

        static Assembly Aufloesen(object s, ResolveEventArgs a)
        {
            string kurz = new AssemblyName(a.Name).Name;
            foreach (var da in AppDomain.CurrentDomain.ReflectionOnlyGetAssemblies()) if (da.GetName().Name == kurz) return da;
            foreach (var o in ordner)
                foreach (var e in new[] { ".dll", ".exe" })
                {
                    string d = Path.Combine(o, kurz + e);
                    if (File.Exists(d)) try { return Assembly.ReflectionOnlyLoadFrom(d); } catch { }
                }
            try { return Assembly.ReflectionOnlyLoad(a.Name); } catch { return null; }
        }

        public static List<string> Lesen(string datei, bool mitMethoden)
        {
            if (!bereit) { AppDomain.CurrentDomain.ReflectionOnlyAssemblyResolve += Aufloesen; bereit = true; }
            string o = Path.GetDirectoryName(datei); ordner.Remove(o); ordner.Insert(0, o);
            var aus = new List<string>();
            var asm = Assembly.ReflectionOnlyLoadFrom(datei);
            Type[] typen;
            try { typen = asm.GetTypes(); } catch (ReflectionTypeLoadException f) { typen = f.Types.Where(t => t != null).ToArray(); aus.Add("  (unvollständig, " + f.LoaderExceptions.Length + " Verweise fehlen)"); }
            foreach (var t in typen)
                try
                {
                    if (!(t.IsPublic || t.IsNestedPublic)) continue;
                    string art = t.IsInterface ? "interface" : t.IsEnum ? "enum" : t.IsValueType ? "struct" : "class";
                    aus.Add("  " + art + " " + t.FullName + Merkmale(t));
                    if (!mitMethoden) continue;
                    if (t.IsEnum) { aus.Add("      " + string.Join(", ", t.GetFields(BindingFlags.Public | BindingFlags.Static).Select(x => x.Name + "=" + x.GetRawConstantValue()).ToArray())); continue; }
                    foreach (var m in t.GetMembers(BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly))
                        try { string z = Mitglied(m); if (z != null) aus.Add("      " + z + Merkmale(m)); }
                        catch (Exception) { aus.Add("      " + m.MemberType + " " + m.Name + " (Verweis fehlt)"); }
                }
                catch (Exception f) { aus.Add("  (Typ nicht lesbar: " + f.GetType().Name + ")"); }
            return aus;
        }

        static string Kurz(Type t)
        {
            if (!t.IsGenericType) return t.Name;
            return t.Name.Split('`')[0] + "<" + string.Join(", ", t.GetGenericArguments().Select(Kurz).ToArray()) + ">";
        }

        static string Parameter(MethodBase m) { return "(" + string.Join(", ", m.GetParameters().Select(p => Kurz(p.ParameterType) + " " + p.Name + (p.IsOptional ? " = …" : "")).ToArray()) + ")"; }

        static string Mitglied(MemberInfo m)
        {
            var me = m as MethodInfo; if (me != null) return me.IsSpecialName ? null : (me.IsStatic ? "static " : "") + Kurz(me.ReturnType) + " " + me.Name + Parameter(me);
            var k = m as ConstructorInfo; if (k != null) return "new" + Parameter(k);
            var e = m as PropertyInfo; if (e != null) return Kurz(e.PropertyType) + " " + e.Name + " {" + (e.CanRead ? " get;" : "") + (e.CanWrite ? " set;" : "") + " }";
            var f = m as FieldInfo; if (f != null) return Kurz(f.FieldType) + " " + f.Name;
            var ev = m as EventInfo; if (ev != null) return "event " + Kurz(ev.EventHandlerType) + " " + ev.Name;
            return null;
        }

        static string Merkmale(MemberInfo m)
        {
            try
            {
                var l = CustomAttributeData.GetCustomAttributes(m).Where(a => Wichtig.IsMatch(a.Constructor.DeclaringType.Name))
                    .Select(a => a.Constructor.DeclaringType.Name.Replace("Attribute", "") + "(" + string.Join(", ", a.ConstructorArguments.Select(x => x.Value + "").Concat(a.NamedArguments.Select(x => x.MemberInfo.Name + "=" + x.TypedValue.Value)).ToArray()) + ")").ToArray();
                return l.Length == 0 ? "" : "  [" + string.Join("] [", l) + "]";
            }
            catch { return ""; }
        }
    }
}
