using AirwaveLog.Server;
using AirwaveLog.Server.Endpoints;
using Microsoft.Extensions.FileProviders;

var builder = WebApplication.CreateSlimBuilder(args);
builder.Services.ConfigureHttpJsonOptions(o =>
{
    o.SerializerOptions.TypeInfoResolverChain.Insert(0, AppJsonContext.Default);
    o.SerializerOptions.TypeInfoResolverChain.Insert(1, ExtraJsonContext.Default);
});

var config = ServerConfig.FromEnvironment();
var broker = new SseBroker();
var cotBroadcaster = new CotBroadcaster();
using var store = new ArchiveStore(config.DataDir, broker, cotBroadcaster);
if (config.SeedDemo) DemoSeed.SeedIfEmpty(store);

using var httpHandler = new SocketsHttpHandler
{
    AllowAutoRedirect = false,
    PooledConnectionLifetime = TimeSpan.FromMinutes(2)
};
using var httpClient = new HttpClient(httpHandler) { Timeout = TimeSpan.FromSeconds(120) };

await using var cotServer = config.CotTcpPort > 0
    ? new CotTcpServer(config.CotTcpPort, cotBroadcaster, () => HttpEndpointHelpers.BuildCotSnapshot(store, null, 50, 300))
    : null;
cotServer?.Start();

var app = builder.Build();
app.Use(async (ctx, next) =>
{
    ctx.Response.Headers["X-Content-Type-Options"] = "nosniff";
    ctx.Response.Headers["X-Frame-Options"] = "DENY";
    ctx.Response.Headers["Referrer-Policy"] = "same-origin";
    await next();
});

SyncEndpoints.Map(app, store, config);
TransmissionEndpoints.Map(app, store, broker, config, httpClient);
IngestAndExportEndpoints.Map(app, store, config);

if (Directory.Exists(config.WebDir))
{
    app.UseStaticFiles(new StaticFileOptions
    {
        FileProvider = new PhysicalFileProvider(config.WebDir),
        RequestPath = "/static"
    });
    app.MapGet("/", () => Results.File(Path.Combine(config.WebDir, "index.html"), "text/html; charset=utf-8"));
}

app.Run();
