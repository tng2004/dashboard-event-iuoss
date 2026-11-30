"""Album ảnh sự kiện."""
import os

# OpenBLAS (đi kèm numpy) cấp phát bộ nhớ theo số luồng CPU, khoảng vài trăm MB mỗi tiến trình trên máy
# nhiều luồng. Ta song song hoá bằng nhiều tiến trình nên chỉ cần 1 luồng. Phải đặt trước khi import numpy.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
