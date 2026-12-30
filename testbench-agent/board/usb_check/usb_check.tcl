# Sets the switches over USB and writes down what the board shows. usb_check.py runs this with quartus_stp.
#   quartus_stp -t usb_check.tcl <settings> <results>
# Each line of the settings has the switches as a hex number and how many milliseconds to wait before reading.
lassign $quartus(args) settings results
proc look {} {  ;# 26 hex digits: 5 for the switches on the board, then 21 for the displays and the lights
    set value [string tolower [read_probe_data -instance_index 0 -value_in_hex]]
    return [string range "[string repeat 0 26]$value" end-25 end]
}
set cable [lindex [get_hardware_names] 0]
set chip [lindex [get_device_names -hardware_name $cable] 0]
puts "Board: $cable, $chip"
set from [open $settings r]
set to [open $results w]
start_insystem_source_probe -hardware_name $cable -device_name $chip
puts "Switches on the board: [string range [look] 0 4]"
set started [clock milliseconds]
set count 0
while {[gets $from line] >= 0} {
    lassign $line setting milliseconds
    write_source_data -instance_index 0 -value_in_hex -value [format %05x [expr {0x40000 | "0x$setting"}]]
    if {$milliseconds > 0} { after $milliseconds }
    puts $to "$setting [string range [look] 5 end]"
    incr count
}
write_source_data -instance_index 0 -value_in_hex -value 00000
end_insystem_source_probe
close $to
puts "Read $count settings in [expr {([clock milliseconds] - $started) / 1000.0}] s"
