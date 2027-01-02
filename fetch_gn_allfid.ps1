$cookie = $(dl-tool.exe ext-cookies firefox giantess.eu.org)
echo "====gn_discuss===="
foreach($fid in @(4,3,2,15,46,26,20,17,65)) {
    echo "====fid$fid===="
    dl-tool.exe fetch-dz  gn_discuss.txt  giantess.eu.org/gnforum2012  $fid -c $cookie -ed 100}
echo "====gn_link===="
foreach($fid in @(54,19,29, 13, 31)) {
    echo "====fid$fid===="
    dl-tool.exe fetch-dz  gn_link.txt  giantess.eu.org/gnforum2012  $fid -c $cookie -ed 100
}
echo "====gn_spec===="
foreach($fid in @(24,27,25)) {
    echo "====fid$fid===="
    dl-tool.exe fetch-dz  gn_spec.txt  giantess.eu.org/gnforum2012  $fid -c $cookie -ed 100
}
echo "====gn_work===="
foreach($fid in @(44,7,10,63,66,43,8,39,12,42, 67)) {
    echo "====fid$fid===="
    dl-tool.exe fetch-dz  gn_work.txt  giantess.eu.org/gnforum2012  $fid -c $cookie -ed 100
}
foreach($d in ls -n d:/docs/gn_2024_2025/gn*){
    echo $d
    cd d:/docs/gn_2024_2025/$d
    if ($d.contains("work")){
        dl-tool batch-dz "$d.txt" -st 20240201 -ed 20251231 -c $cookie
    }
    else {
        # dl-tool batch-dz "$d.txt" -st 20240201 -ed 20251231 -c $cookie -a
    }
    
}