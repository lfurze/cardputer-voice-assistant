import gc, micropython
gc.collect()
print("mem_free :", gc.mem_free())
print("mem_alloc:", gc.mem_alloc())
