#requires -Version 7.0
<#
.SYNOPSIS
Рисует выделения на чистом обезличенном снимке 1С. Примеры в editorial.md.
.PARAMETER Marks
Массив хеш-таблиц. Для frame и button задайте левый верхний и правый
нижний углы по оси обводки, для arrow и menuArrow — начало и остриё.
Вкладки форм выделяйте жёлтым текстовыделителем marker без рамки.
Задайте углы внутри вкладки, включая крайние пиксели выделения.
.EXAMPLE
-Marks @(@{marker=110,258,205,274}, @{frame=649,276,706,298})
Вкладка «Товары» и прямоугольная рамка кнопки «Отчет».
.PARAMETER Hand
Координаты кончика пальца. На снимке результата курсор обычно не нужен.
#>
param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$Sha256,
    [Parameter(Mandatory)][string]$Output,
    [Parameter(Mandatory)][hashtable[]]$Marks,
    [ValidateCount(2,2)][int[]]$Hand
)

$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw 'Нужен PowerShell 7 в Windows' }
$src = (Get-Item -LiteralPath $Source).FullName
$dst = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
$repo = (Split-Path $PSScriptRoot -Parent) + '\'
if ($dst.StartsWith($repo, [StringComparison]::OrdinalIgnoreCase) -or
    [IO.Path]::GetExtension($dst) -ne '.png' -or (Test-Path -LiteralPath $dst)) {
    throw 'Для результата укажите новый PNG вне репозитория'
}
if ((Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash -ne $Sha256) {
    throw 'Исходник изменился. Перепроверьте координаты выделений'
}

if (-not ('ScreenshotMarks1C' -as [type])) {
    Add-Type -ReferencedAssemblies System.Drawing.Common,System.Drawing.Primitives,System.Runtime.InteropServices -TypeDefinition @'
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;

public static class ScreenshotMarks1C {
    // Эталон — авторская рамка «Отправитель». Сдвиг на 1 px вправо и вниз.
    // На белом фоне у верхнего/левого края получаем 239, у нижнего/правого — 231.
    const int Gray = 191;
    const int Radius = 12;
    const int Offset = 1;
    public const int Padding = Radius + Offset;

    static double[] Gaussian() {
        const double sigma = 3;
        var weights = new double[2*Radius+1];
        double sum = 0;
        for (int i=-Radius; i<=Radius; i++) {
            weights[i+Radius] = Math.Exp(-i*i/(2*sigma*sigma));
            sum += weights[i+Radius];
        }
        for (int i=0; i<weights.Length; i++) weights[i] /= sum;
        return weights;
    }

    static double[,] Shadow(double[,] mask) {
        int w = mask.GetLength(0), h = mask.GetLength(1);
        var weights = Gaussian();
        var horizontal = new double[w,h];
        var shade = new double[w,h];
        // Размываем общую маску в два прохода. Округление между ними
        // важно для совпадения полутонов у углов и на сетке таблицы.
        for (int x=0; x<w; x++)
        for (int y=0; y<h; y++) {
            if (mask[x,y]==0) continue;
            for (int i=-Radius; i<=Radius; i++) {
                int u = x+Offset+i;
                if (u>=0 && u<w) horizontal[u,y] += mask[x,y]*weights[i+Radius];
            }
        }
        for (int x=0; x<w; x++)
        for (int y=0; y<h; y++) {
            double alpha = Math.Round(255*horizontal[x,y]);
            if (alpha==0) continue;
            for (int j=-Radius; j<=Radius; j++) {
                int v = y+Offset+j;
                if (v>=0 && v<h) shade[x,v] += alpha*weights[j+Radius];
            }
        }
        return shade;
    }

    static int Blend(int channel, int alpha, double ink, int target) {
        // В образце тень смешивается с фоном в долях 1/256 до нанесения обводки.
        int shaded = (channel*(256-alpha) + Gray*alpha)/256;
        return (int)Math.Round(shaded*(1-ink) + target*ink);
    }

    public static void Apply(Bitmap image, Bitmap mask, int left, int top, bool cursor) {
        int scale = cursor ? 1 : 4;
        int w = mask.Width/scale, h = mask.Height/scale;
        var coverage = new double[w,h];
        if (cursor) {
            for (int x=0; x<w; x++)
            for (int y=0; y<h; y++) coverage[x,y] = mask.GetPixel(x,y).A/255.0;
        } else {
            // Усредняем маску 4×4, сам снимок не масштабируем.
            var data = mask.LockBits(new Rectangle(0,0,w*4,h*4), ImageLockMode.ReadOnly, PixelFormat.Format24bppRgb);
            try {
                var pixels = new byte[data.Stride*h*4];
                Marshal.Copy(data.Scan0,pixels,0,pixels.Length);
                for (int x=0; x<w; x++)
                for (int y=0; y<h; y++) {
                    int sum = 0;
                    for (int i=0; i<4; i++)
                    for (int j=0; j<4; j++) sum += pixels[(4*y+j)*data.Stride+(4*x+i)*3];
                    coverage[x,y] = sum/(16*255.0);
                }
            } finally { mask.UnlockBits(data); }
        }
        var shade = Shadow(coverage);
        for (int x=0; x<w; x++)
        for (int y=0; y<h; y++) {
            int u=left+x, v=top+y;
            if (u<0 || v<0 || u>=image.Width || v>=image.Height) continue;
            double ink = cursor ? 0 : coverage[x,y];
            int s = (int)Math.Round(shade[x,y]);
            if (ink==0 && s==0) continue;
            Color c = image.GetPixel(u,v);
            if (cursor && c.R>=200 && c.G<=120 && c.B<=120) continue;
            image.SetPixel(u,v,Color.FromArgb(Blend(c.R,s,ink,255), Blend(c.G,s,ink,0), Blend(c.B,s,ink,0)));
        }
    }

    public static void Highlight(Bitmap image, int x, int y, int r, int b) {
        if (r<x || b<y) throw new ArgumentException("Проверьте углы выделения маркером");
        // Авторский текстовыделитель 1С. Белый фон становится #ffff8c,
        // чёрные буквы остаются чёрными. У маркера нет обводки и тени.
        for (int v=y; v<=b; v++)
        for (int u=x; u<=r; u++) {
            Color c = image.GetPixel(u,v);
            image.SetPixel(u,v,Color.FromArgb(c.R,c.G,c.B*141/256));
        }
    }

    public static void Draw(Graphics g, Pen pen, string kind, int x, int y, int r, int b) {
        int dx=r-x, dy=b-y;
        using var path = new GraphicsPath();
        switch (kind) {
            case "frame":
                if (dx<3 || dy<3) throw new ArgumentException("Проверьте углы рамки");
                g.DrawRectangle(pen,x,y,dx,dy);
                break;
            case "button":
                if (dy<3 || dx<dy) throw new ArgumentException("Проверьте размеры кнопки");
                path.AddArc(x,y,dy,dy,90,180);
                path.AddArc(r-dy,y,dy,dy,270,180);
                path.CloseFigure();
                g.DrawPath(pen,path);
                break;
            case "arrow":
                double length = Math.Sqrt((double)dx*dx + (double)dy*dy);
                if (length<21) throw new ArgumentException("Нет места для наконечника");
                PointF Back(int along, int side) => new PointF(
                    (float)(r-(along*dx+side*dy)/length), (float)(b-(along*dy-side*dx)/length));
                var neck = Back(17,0);
                g.DrawLine(pen,new PointF(x,y),neck);
                g.FillPolygon(Brushes.White,new[]{new PointF(r,b),Back(21,6),neck,Back(21,-6)});
                break;
            case "menuarrow":
                // Слева от меню — плавная скобка с выносом 28 px. Нижний
                // конец направлен в верхний левый угол обводки команды.
                if (x<30 || dy<40) throw new ArgumentException("Нет места для скобки слева от меню");
                float mid = y+(dy-16)/2f;
                float bend = Math.Min(24,(mid-y)*.375f);
                path.AddBezier(x,y,x-20,y+17,x-28,mid-bend,x-28,mid);
                path.AddBezier(x-28,mid,x-28,mid+bend,r-25,b-33,r-11,b-15);
                g.DrawPath(pen,path);
                g.FillPolygon(Brushes.White,new[]{new PointF(r,b),new PointF(r-8.8f,b-22.15f),
                    new PointF(r-11.4f,b-15.2f),new PointF(r-18.8f,b-14.65f)});
                break;
            default: throw new ArgumentException("Неизвестный тип выделения: "+kind);
        }
    }
}
'@
}

function Add-HandCursor([Drawing.Bitmap]$Image, [int]$X, [int]$Y) {
    $raw = [IO.File]::ReadAllBytes("$env:windir\Cursors\aero_link.cur")
    $count = [BitConverter]::ToUInt16($raw,4)
    for ($i=6; $i -lt 6+16*$count; $i+=16) {
        if ($raw[$i] -ne 32 -or $raw[$i+1] -ne 32) { continue }
        $start = [BitConverter]::ToInt32($raw,$i+12)
        if ([BitConverter]::ToInt32($raw,$start) -ne 40 -or
            [BitConverter]::ToInt16($raw,$start+14) -ne 32) { continue }
        $left = $X - [BitConverter]::ToUInt16($raw,$i+4)
        $top = $Y - [BitConverter]::ToUInt16($raw,$i+6)
        $pad = [ScreenshotMarks1C]::Padding
        $size = 32 + 2*$pad
        $ptr = [Drawing.Bitmap]::new($size,$size)
        $g = [Drawing.Graphics]::FromImage($Image)
        try {
            for ($dy=0; $dy -lt 32; $dy++) {
                for ($dx=0; $dx -lt 32; $dx++) {
                    $offset = $start+40+4*((31-$dy)*32+$dx)
                    $ptr.SetPixel($dx+$pad,$dy+$pad,[Drawing.Color]::FromArgb([BitConverter]::ToInt32($raw,$offset)))
                }
            }
            [ScreenshotMarks1C]::Apply($Image,$ptr,($left-$pad),($top-$pad),$true)
            $g.DrawImage($ptr,[Drawing.Rectangle]::new($left,$top,32,32),$pad,$pad,32,32,[Drawing.GraphicsUnit]::Pixel)
        } finally {
            $g.Dispose()
            $ptr.Dispose()
        }
        return
    }
    throw 'В aero_link.cur нет стандартного курсора 32×32'
}

$original = [Drawing.Bitmap]::new($src)
try {
    $w,$h = $original.Width,$original.Height
    $image = [Drawing.Bitmap]::new($w,$h,[Drawing.Imaging.PixelFormat]::Format24bppRgb)
    $canvas = [Drawing.Graphics]::FromImage($image)
    try { $canvas.DrawImage($original,0,0,$w,$h) }
    finally { $canvas.Dispose() }
    $image.SetResolution($original.HorizontalResolution,$original.VerticalResolution)
} finally { $original.Dispose() }

try {
    $mask = [Drawing.Bitmap]::new(($w*4),($h*4),[Drawing.Imaging.PixelFormat]::Format24bppRgb)
    $g = [Drawing.Graphics]::FromImage($mask)
    $pen = [Drawing.Pen]::new([Drawing.Color]::White,3)
    try {
        $g.Clear([Drawing.Color]::Black)
        $g.SmoothingMode = 'AntiAlias'
        $g.PixelOffsetMode = 'HighQuality'
        $g.ScaleTransform(4,4)
        $g.TranslateTransform(0.5,0.5)
        foreach ($mark in $Marks) {
            $kind = [string]($mark.Keys | Select-Object -First 1)
            $coords = [int[]]$mark[$kind]
            if ($mark.Count -ne 1 -or $coords.Length -ne 4) { throw 'Нужны тип и четыре координаты' }
            $x,$y,$r,$b = $coords
            if ($x -lt 0 -or $x -ge $w -or $r -lt 0 -or $r -ge $w -or
                $y -lt 0 -or $y -ge $h -or $b -lt 0 -or $b -ge $h) { throw "За границами снимка: $coords" }
            if ($kind -eq 'marker') {
                [ScreenshotMarks1C]::Highlight($image,$x,$y,$r,$b)
            } else {
                [ScreenshotMarks1C]::Draw($g,$pen,$kind.ToLowerInvariant(),$x,$y,$r,$b)
            }
        }
        $g.Flush()
        [ScreenshotMarks1C]::Apply($image,$mask,0,0,$false)
    } finally {
        $g.Dispose()
        $pen.Dispose()
        $mask.Dispose()
    }
    if ($Hand) {
        if ($Hand[0] -lt 0 -or $Hand[0] -ge $w -or $Hand[1] -lt 0 -or $Hand[1] -ge $h) {
            throw 'Курсор за границами снимка'
        }
        Add-HandCursor $image $Hand[0] $Hand[1]
    }
    # Сохраняем RGB без лишнего альфа-канала. Move не заменит чужой файл.
    $temp = Join-Path (Split-Path -Parent $dst) ([IO.Path]::GetRandomFileName())
    try {
        $image.Save($temp,[Drawing.Imaging.ImageFormat]::Png)
        [IO.File]::Move($temp,$dst)
    } finally { [IO.File]::Delete($temp) }
} finally { $image.Dispose() }
