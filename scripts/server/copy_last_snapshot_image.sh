#!/bin/bash

# from within docker container
cp `ls -t /config/media/gallery/$1/$2_*.jpg | head -1` /config/media/last/$2_last.jpg

