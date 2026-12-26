// Read the installed game's voice assets through CUE4Parse. Do not transcode,
// deploy, or write anything into the game. Keep the codec payload in memory.
using CUE4Parse.FileProvider;
using CUE4Parse.Compression;
using CUE4Parse.UE4.Assets;
using CUE4Parse.UE4.Assets.Exports.Sound;
using CUE4Parse.UE4.Versions;
using CUE4Parse.MappingsProvider.Usmap;
using CUE4Parse_Conversion.Sounds;
using Newtonsoft.Json;
using System.Security.Cryptography;

if (args.Length != 4) throw new ArgumentException("Expected Paks, USMAP, Oodle DLL and report paths");
await OodleHelper.InitializeAsync(Path.GetFullPath(args[2]));
using var provider = new DefaultFileProvider(Path.GetFullPath(args[0]), SearchOption.TopDirectoryOnly,
    new VersionContainer(EGame.GAME_UE5_8),StringComparer.OrdinalIgnoreCase);
provider.MappingsContainer = new FileUsmapTypeMappingsProvider(Path.GetFullPath(args[1]));
CUE4Parse.Globals.FatalObjectSerializationErrors = true;
provider.Initialize();
await provider.MountAsync();
provider.PostMount();
var packages = provider.MountedVfs.SelectMany(fs=>fs.Files.Values)
    .Where(f=>f.IsUePackage && f.Path.StartsWith("PUKEY_GODDESS_SHOT_TRICK/Content/Bacchus/Audio/Voice/",StringComparison.Ordinal))
    .OrderBy(f=>f.Path,StringComparer.Ordinal).ToList();
using var report=new StreamWriter(args[3]);
foreach (var item in packages) {
    var package=(IoPackage)provider.LoadPackage(item);
    var voices=new List<USoundWave>();
    for(int index=0;index<package.ExportMapLength;index++){
        if (((IPackage)package).GetExport(index) is USoundWave wave)
            voices.Add(wave);
    }
    var sound=voices.Single();
    if(sound.bStreaming) {
        var stream=sound.RunningPlatformData;
        if(stream?.Chunks == null || stream.NumChunks!=stream.Chunks.Length || stream.NumChunks==0)
            throw new InvalidDataException("Missing chunks: "+item.Path);
        foreach(var chunk in stream.Chunks) {
            if(chunk.AudioDataSize<0 || chunk.BulkData?.Data==null || chunk.AudioDataSize>chunk.BulkData.Data.Length)
                throw new InvalidDataException("Invalid chunk: "+item.Path);
        }
    }
    sound.Decode(false,out var format,out var payload);
    if (payload is not {Length:>0}) throw new InvalidDataException(item.Path);
    report.WriteLine(JsonConvert.SerializeObject(new {
        path=item.Path,key=Path.GetFileNameWithoutExtension(item.Path),
        object_path=sound.GetPathName(),format,streaming=sound.bStreaming,
        bytes=payload.Length,binka_sha256=Convert.ToHexStringLower(SHA256.HashData(payload))
    }));
}
Console.WriteLine($"Hashed {packages.Count} original voice streams");
