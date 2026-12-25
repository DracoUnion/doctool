$pref = '龙哥 AI 学院：'

foreach($f in ls -n "$pref*.md") {
    $n = $f.replace('.md', '')
    echo $n
    if (Test-Path "$n.pub") {
        continue
    }
    auto-video gen $f -pb
    pub-tool bili-video "$n.mp4"
    pub-tool xhs-vid "$n.mp4"
    touch "$n.pub"
}