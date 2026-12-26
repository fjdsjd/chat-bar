// Read gameplay data tables, scripts, localizations, voice names and UI.
// Use the current installation's own reflection mapping and a local parser.
using CUE4Parse.FileProvider;
using CUE4Parse.UE4.Assets;
using CUE4Parse.UE4.Versions;
using CUE4Parse.Compression;
using CUE4Parse.MappingsProvider.Usmap;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Serilog;
using System.Security.Cryptography;

if (args.Length != 4) throw new ArgumentException("Expected paths to Paks, parser lab, output and USMAP");
var source = Path.GetFullPath(args[0]);
var lab = Path.GetFullPath(args[1]);
var output = Path.GetFullPath(args[2]);
var map = args[3];
var hash = Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(map)));
var oodle = Path.Combine(lab,"build-27229662/oo2core_9_win64.dll");
if (!File.Exists(oodle)) throw new FileNotFoundException(oodle);
Directory.CreateDirectory(output);
Log.Logger = new LoggerConfiguration().MinimumLevel.Warning().WriteTo.Console().CreateLogger();
CUE4Parse.CUE4ParseLog.UseLogger(Log.Logger);
CUE4Parse.Globals.FatalObjectSerializationErrors = true;
await OodleHelper.InitializeAsync(oodle);
using var provider = new DefaultFileProvider(source, SearchOption.TopDirectoryOnly,
    new VersionContainer(EGame.GAME_UE5_8), StringComparer.OrdinalIgnoreCase);
provider.ReadScriptData = true;
provider.MappingsContainer = new FileUsmapTypeMappingsProvider(map);
provider.Initialize();
await provider.MountAsync();
provider.PostMount();
var paths = provider.MountedVfs.SelectMany(x => x.Files.Values).Where(f => f.IsUePackage)
    .OrderBy(f => f.Path, StringComparer.Ordinal).ToArray();
File.WriteAllLines(Path.Combine(output, "paths.txt"), paths.Select(f => f.Path));
using var writer = new StreamWriter(Path.Combine(output, "story.jsonl"));
using var rules = new StreamWriter(Path.Combine(output, "gameplay.jsonl"));
var read = 0;
foreach (var file in paths)
{
    string path = file.Path;
    bool script = path.Contains("/EventScript/");
    bool gameplay = path.Contains("/Gameplay/MainGame/") && (path.Contains("/DA_") || path.Contains("/DT_"));
    bool table = path.Contains("/Text/DA_LocalizeTextData_");
    bool widget = path.Contains("/Art/UI/") && new string[] { "Title", "Setting", "Config", "Option", "DialogueText", "WB_Boot" }
        .Any(w => Path.GetFileName(path).Contains(w));
    if (!(script || table || widget || gameplay)) continue;
    var package = (IoPackage)provider.LoadPackage(file);
    var objects = new List<JToken>();
    for (var i = 0; i < package.ExportMapLength; i++)
    {
        string type = package.ResolveObjectIndex(package.ExportMap[i].ClassIndex)?.Name.Text;
        if (!widget && !gameplay && !(type is "BCS_ChobiCommand_Dialogue" or "BCS_ChobiCommand_DialogueNoVoice"
                or "CBS_Command_RunScript" or "LocalizeTextData")) continue;
        if (widget && package.NameMap[package.ExportMap[i].ObjectName.NameIndex].Name.StartsWith("Default__")) continue;
        var obj = ((IPackage)package).GetExport(i)!;
        if (gameplay) {
            var gameData = JObject.FromObject(obj);
            gameData["File"] = path;
            rules.WriteLine(gameData.ToString(Formatting.None));
            continue;
        }
        if (widget) objects.Add(JToken.FromObject(obj));
        if (obj.ExportType is not ("BCS_ChobiCommand_Dialogue" or "BCS_ChobiCommand_DialogueNoVoice"
                or "CBS_Command_RunScript" or "LocalizeTextData")) continue;
        var token = JObject.FromObject(obj);
        var objectPath = obj.GetPathName();
        if (script && !objectPath.StartsWith("/Game/"))
            objectPath = package.Name+"."+Path.GetFileNameWithoutExtension(path)+":"+objectPath;
        writer.WriteLine(JsonConvert.SerializeObject(new {path = objectPath, type = obj.ExportType, properties = token["Properties"]}));
    }
    if (widget) File.WriteAllText(Path.Combine(output, Path.GetFileNameWithoutExtension(path) + ".json"),
        JsonConvert.SerializeObject(objects, Formatting.Indented));
    read++;
}
Console.WriteLine($"Read {read} packages of {paths.Length} total, mapping SHA256 {hash}");
