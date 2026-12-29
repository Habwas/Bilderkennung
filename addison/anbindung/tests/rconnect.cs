// Nachbau von rconnect.definitions.dll für den Test
using System; using System.Collections.Generic;
namespace RConnect.Definitions {
    public class Enums { public enum OpenMode { Normal, DisabledAuthentication, BbsExeExclusive, UseEmbedded } public enum KontaktType { Kontakt = 0, Ehegatte = 3 } public enum Kontoinhaber { Steuerpflichtiger, Ehegatte, Beide } }
    public enum MandantLoadContext { Mandant }
    public class Bankverbindung {
        public string Bankbezeichnung { get; set; } public string IBAN { get; set; } public string Konto { get; set; } public bool Privat { get; set; }
        public string KontoInhaber { get; set; } public Enums.Kontoinhaber Kontoinhaber { get; set; }
    }
    public interface IKontaktPerson { string Name { get; set; } string Vorname { get; set; } }
    public interface IKontakt { string Name { get; set; } string Name2 { get; set; } IKontaktPerson PersonDaten { get; } List<Bankverbindung> Bankverbindungen { get; } }
    public interface IKind { IKontakt Kontakt { get; set; } }
    public interface IMandantenDaten { List<IKind> GetKinder(); IKontakt GetKontaktInterface(Enums.KontaktType t); List<Bankverbindung> Bankverbindungen { get; } }
    public interface IMandant { uint MandantNr { get; } IMandantenDaten GetMandantenInterface(DateTime? d); }
    public interface IContext { }
    public interface IBOLibrary { IContext Lock(); void UnLock(); bool IsOpen(); bool Close(); IMandant GetMandant(uint nr, bool kanzlei); IMandant GetMandant(uint nr, MandantLoadContext c); IMandanten GetMandanten(bool k); IPortalNachrichtenVerwaltung GetPortalNachrichtenVerwaltung(); }
    public interface IMandanten : IEnumerable<IMandant> { uint Count { get; } }
    public interface IPortalNachricht { void Update(bool v); string Beschreibung { get; } DateTime Empfangen { get; } bool IsVerarbeitet { get; } string Datei { get; } }
    public interface IPortalNachrichtDaten : IPortalNachricht { string Typ { get; } string Notiz { get; } string Referenz { get; } Guid? Id { get; } string Sachgebiet { get; } }
    public interface IPortalNachrichtenVerwaltung { List<IPortalNachrichtDaten> GetPortalNachrichten(uint nr, bool k); List<IPortalNachrichtDaten> GetPortalNachrichten(uint nr, bool k, string typ); }
    class Alle : List<IMandant>, IMandanten { uint IMandanten.Count { get { return 3; } } }
    class M : IMandant { public uint MandantNr { get; set; } public IMandantenDaten GetMandantenInterface(DateTime? d) { return null; } }
    class N : IPortalNachrichtDaten {
        public string Typ { get; set; } public string Notiz { get { return "Beleg Mustermann.pdf"; } } public string Referenz { get; set; } public Guid? Id { get { return null; } }
        public string Sachgebiet { get { return "Portal"; } } public string Beschreibung { get { return "Erika Mustermann"; } } public DateTime Empfangen { get; set; }
        public bool IsVerarbeitet { get; set; } public string Datei { get { throw new Exception("nicht anfassen"); } } public void Update(bool v) { throw new Exception("nicht anfassen"); }
    }
    class Post : IPortalNachrichtenVerwaltung {
        public List<IPortalNachrichtDaten> GetPortalNachrichten(uint nr, bool k, string typ) { throw new Exception(); }
        public List<IPortalNachrichtDaten> GetPortalNachrichten(uint nr, bool k) {
            var l = new List<IPortalNachrichtDaten>();
            if (nr == 10044 && Environment.GetEnvironmentVariable("KAPUTT") != null) throw new Exception("Mandant 10044 gesperrt");
            if (nr == 10023) { l.Add(new N { Typ = "Documents", Referenz = "a", Empfangen = new DateTime(2026, 12, 27) }); l.Add(new N { Typ = "Documents", Referenz = "b", Empfangen = new DateTime(2026, 12, 28) }); l.Add(new N { Typ = "Documents", Referenz = "c", IsVerarbeitet = true }); }
            if (nr == 10044) l.Add(new N { Typ = "Payroll", Referenz = "d", Empfangen = new DateTime(2026, 11, 1) });
            return l;
        }
    }
    class Mensch : IKontakt, IKontaktPerson, IKind {
        public string Name { get; set; } public string Name2 { get; set; } public string Vorname { get; set; }
        public IKontaktPerson PersonDaten { get { return this; } } public IKontakt Kontakt { get { return this; } set { } }
        public List<Bankverbindung> Bankverbindungen { get { return new List<Bankverbindung> { Lib.Bank("DKB") }; } }
    }
    class Kontext : IContext { }
    class Lib : IBOLibrary, IMandant, IMandantenDaten {
        bool kontext;
        public IContext Lock() { kontext = true; return new Kontext(); } public void UnLock() { if (!kontext) throw new Exception("ohne Lock"); kontext = false; }
        void Pruefen() { if (!kontext) throw new Exception("Kein Kontext angelegt!!."); }
        public uint MandantNr { get { return 10023; } }
        public IMandanten GetMandanten(bool k) { Pruefen(); var a = new Alle(); foreach (uint n in new uint[] { 10044, 10023, 10050 }) a.Add(new M { MandantNr = n }); return a; }
        public IPortalNachrichtenVerwaltung GetPortalNachrichtenVerwaltung() { Pruefen(); return new Post(); }
        internal static Bankverbindung Bank(string n) { return new Bankverbindung { Bankbezeichnung = n, IBAN = "DE12345678901234567890", Kontoinhaber = Enums.Kontoinhaber.Beide }; }
        public bool IsOpen() { return true; } public bool Close() { if (kontext) throw new Exception("Kontext noch offen"); return true; }
        public IMandant GetMandant(uint nr, bool k) { Pruefen(); return this; } public IMandant GetMandant(uint nr, MandantLoadContext c) { return this; }
        public IMandantenDaten GetMandantenInterface(DateTime? d) { return this; }
        public List<IKind> GetKinder() { return new List<IKind> { new Mensch { Name = "Mustermann", Vorname = "Paul" }, new Mensch { Name = "Mustermann", Vorname = "Lena" } }; }
        public IKontakt GetKontaktInterface(Enums.KontaktType t) { return new Mensch(); }
        public List<Bankverbindung> Bankverbindungen { get { return new List<Bankverbindung> { Bank("Sparkasse Zwickau"), Bank("DKB") }; } }
    }
    public class ResourceConnection {
        public enum ConnectionType { ADDISON, Akte }
        public static ConnectionType? CurrentConnectionType { get; set; }
        public static IBOLibrary ConnectToLibrary() {
            if (CurrentConnectionType != ConnectionType.ADDISON) throw new Exception("CurrentConnectionType ist null.");
            if (Environment.GetEnvironmentVariable("NUR_BESTEHEND") != null) throw new Exception("innen");
            return new Lib();
        }
        public static IBOLibrary ConnectToLibrary(Enums.OpenMode modus) { if (modus != Enums.OpenMode.UseEmbedded) throw new Exception(); return new Lib(); }
    }
}
