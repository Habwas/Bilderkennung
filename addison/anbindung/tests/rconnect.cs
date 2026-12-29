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
    public interface IMandant { IMandantenDaten GetMandantenInterface(DateTime? d); }
    public interface IBOLibrary { bool IsOpen(); bool Close(); IMandant GetMandant(uint nr, bool kanzlei); IMandant GetMandant(uint nr, MandantLoadContext c); }
    class Mensch : IKontakt, IKontaktPerson, IKind {
        public string Name { get; set; } public string Name2 { get; set; } public string Vorname { get; set; }
        public IKontaktPerson PersonDaten { get { return this; } } public IKontakt Kontakt { get { return this; } set { } }
        public List<Bankverbindung> Bankverbindungen { get { return new List<Bankverbindung> { Lib.Bank("DKB") }; } }
    }
    class Lib : IBOLibrary, IMandant, IMandantenDaten {
        internal static Bankverbindung Bank(string n) { return new Bankverbindung { Bankbezeichnung = n, IBAN = "DE12345678901234567890", Kontoinhaber = Enums.Kontoinhaber.Beide }; }
        public bool IsOpen() { return true; } public bool Close() { return true; }
        public IMandant GetMandant(uint nr, bool k) { return this; } public IMandant GetMandant(uint nr, MandantLoadContext c) { return this; }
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
