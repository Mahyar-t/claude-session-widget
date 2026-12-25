"""Build the VS Code extension: python build_vsix.py [publisher]

The publisher must be your own publisher ID on the Marketplace. The default is in
vscode/package.json.
"""
import json
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

here = Path(__file__).parent
package = json.loads((here / "vscode/package.json").read_text("utf-8"))
if len(sys.argv) > 1:
    package["publisher"] = sys.argv[1]
files = {"package.json": json.dumps(package, indent=2).encode(), **{
    name: (here / "vscode" / name).read_bytes() for name in ("extension.js", "uv.js", "dots.js", "panel.js", "panel.css", "sessions.svg", "fonts/Doto.woff2",
                                                             "fonts/Doto-LICENSE.txt", "fonts/DMMono.woff2", "fonts/DMMono-LICENSE.txt")}}
files["README.md"] = (here / "vscode/README.md").read_bytes()  # the page on the Marketplace
for name in ("session_widget.py", "sessions.py", "icon.png", "LICENSE"):
    files[name] = (here / name).read_bytes()
assets = [("Microsoft.VisualStudio.Code.Manifest", "package.json"),
          ("Microsoft.VisualStudio.Services.Content.Details", "README.md"),
          ("Microsoft.VisualStudio.Services.Icons.Default", "icon.png"),
          ("Microsoft.VisualStudio.Services.Content.License", "LICENSE")]
manifest = f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
  <Metadata>
    <Identity Language="en-US" Id="{package['name']}" Version="{package['version']}" Publisher="{escape(package['publisher'])}"/>
    <DisplayName>{escape(package['displayName'])}</DisplayName>
    <Description xml:space="preserve">{escape(package['description'])}</Description>
    <Tags>{escape(','.join(package['keywords']))}</Tags>
    <Categories>{escape(','.join(package['categories']))}</Categories>
    <GalleryFlags>Public</GalleryFlags>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="{escape(package['engines']['vscode'])}"/>
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="ui"/>
      <Property Id="Microsoft.VisualStudio.Services.Links.Source" Value="{escape(package['repository']['url'])}"/>
      <Property Id="Microsoft.VisualStudio.Services.Links.GitHub" Value="{escape(package['repository']['url'])}"/>
      <Property Id="Microsoft.VisualStudio.Services.Links.Support" Value="{escape(package['bugs']['url'])}"/>
      <Property Id="Microsoft.VisualStudio.Services.Links.Learn" Value="{escape(package['homepage'])}"/>
    </Properties>
    {'<License>extension/LICENSE</License>' if 'LICENSE' in files else ''}
    <Icon>extension/icon.png</Icon>
  </Metadata>
  <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>
  <Dependencies/>
  <Assets>
    {''.join(f'<Asset Type="{kind}" Path="extension/{name}" Addressable="true"/>' for kind, name in assets if name in files)}
  </Assets>
</PackageManifest>
"""
types = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="json" ContentType="application/json"/><Default Extension="js" ContentType="application/javascript"/><Default Extension="woff2" ContentType="font/woff2"/><Default Extension="txt" ContentType="text/plain"/><Default Extension="css" ContentType="text/css"/><Default Extension="svg" ContentType="image/svg+xml"/><Default Extension="py" ContentType="text/x-python"/><Default Extension="png" ContentType="image/png"/><Default Extension="md" ContentType="text/markdown"/><Default Extension="vsixmanifest" ContentType="text/xml"/><Override PartName="/extension/LICENSE" ContentType="text/plain"/></Types>
"""
target = here / f"{package['name']}-{package['version']}.vsix"
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
    archive.writestr("extension.vsixmanifest", manifest)
    archive.writestr("[Content_Types].xml", types)
    for name, data in files.items():
        archive.writestr("extension/" + name, data)
print(target)
